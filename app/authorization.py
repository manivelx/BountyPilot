import time, hashlib, json
from .domain import AuthorizationRecord, ExecutionGrant, ExecutionAttempt, as_record

class AuthorizationService:
    """Target-authorization authority with explicit operator escalation.

    This service intentionally has no command/tool allowlist. Policy determines
    whether concrete targets are currently authorized. An authorization problem
    becomes an operator decision request rather than a silent denial.
    """
    def __init__(self, store, policy, bus=None):
        self.store = store
        self.policy = policy
        self.bus = bus

    @staticmethod
    def operation_hash(tool, args):
        operation={k:v for k,v in (args or {}).items() if k not in {'_task_id','_proposal_id'}}
        return hashlib.sha256(json.dumps({'tool':tool,'args':operation},sort_keys=True,default=str).encode()).hexdigest()

    def scope_snapshot(self, mission):
        keys=('network_scope','code_scope','exclusions','rules','forbidden_actions','rate_limit')
        config=json.loads(mission['config'] or '{}')
        program=self.store.get_program(mission['program_id']) if mission['program_id'] else None
        program_config=json.loads(program['config'] or '{}') if program else {}
        return {'scope':self.policy.scope.summary(),'mission_terms':{k:config.get(k) for k in keys},'program_terms':{k:program_config.get(k) for k in keys}}

    async def evaluate(self, mission_id, tool, args, proposal_id='', action='execute'):
        mission = self.store.get_mission(mission_id)
        if not mission:raise ValueError('MISSION_NOT_FOUND')
        allowed, reason = self.policy.check(tool, args)
        if self.store.getkv(mission_id,'stop_requested',False):allowed,reason=False,'MANUAL_STOP'
        program_id = (mission['program_id'] if mission and 'program_id' in mission.keys() else None) or mission_id
        target = str((args or {}).get('_bountypilot_target') or (args or {}).get('target') or (args or {}).get('url') or (args or {}).get('host') or (args or {}).get('repo') or '')
        record = AuthorizationRecord(program_id, mission_id, action, target, 'authorized' if allowed else 'requires_operator', reason, proposal_id=proposal_id, basis='target-only deterministic policy')
        self.store.save_authorization_record(record)
        if not allowed:
            if self.bus:
                await self.bus.emit(mission_id, 'authorization.required', {
                    'decision_id': record.id,
                    'proposal_id': proposal_id,
                    'tool': tool,
                    'target': target,
                    'reason': reason,
                    'action': 'operator_review',
                    'message': 'BountyPilot could not prove this action is inside the current authorization boundary. Operator review is required; nothing was executed.'
                })
            return {'allowed': False, 'status': 'requires_operator', 'reason': reason, 'decision_id': record.id, 'record': as_record(record)}
        if self.bus:
            await self.bus.emit(mission_id, 'authorization.granted', {'decision_id': record.id, 'tool': tool, 'target': target, 'reason': reason})
        grant = ExecutionGrant(record.id, program_id, mission_id, action, target, scope_snapshot=self.scope_snapshot(mission), expires_at=time.time()+300, operation_sha256=self.operation_hash(tool,args))
        self.store.save_execution_grant(grant)
        return {'allowed': True, 'status': 'authorized', 'reason': reason, 'decision_id': record.id, 'grant_id': grant.id, 'record': as_record(record), 'grant': as_record(grant)}

    def start_attempt(self, mission_id, operation, target='', task_id='', grant_id='', args=None):
        mission = self.store.get_mission(mission_id)
        if not mission:raise ValueError('MISSION_NOT_FOUND')
        program_id = (mission['program_id'] if mission and 'program_id' in mission.keys() else None) or mission_id
        # The grant is the authoritative execution target. Older callers may pass
        # a hostname while the authorization proposal stored its canonical URL;
        # when no concrete args are available, bind the attempt to the issued grant
        # rather than manufacturing a second target identity.
        if grant_id and not args:
            grant_row=self.store.db.execute('SELECT target FROM execution_grants WHERE id=?',(grant_id,)).fetchone()
            if grant_row and grant_row['target']:
                target=str(grant_row['target'])
        attempt = ExecutionAttempt(program_id, mission_id, operation, target=target, task_id=task_id, grant_id=grant_id)
        check_args=dict(args or {})
        if target and not any(check_args.get(k) for k in ('_bountypilot_target','target','url','host','repo','path')):
            check_args['_bountypilot_target']=target
        allowed,reason=self.policy.check(operation,check_args)
        if not allowed:raise ValueError('AUTHORIZATION_CHANGED:'+reason)
        if args:
            hash_args=dict(args)
            if target and not any(hash_args.get(k) for k in ('_bountypilot_target','target','url','host','repo','path')):
                hash_args['_bountypilot_target']=target
            operation_sha256=self.operation_hash(operation,hash_args)
        else:
            # Compatibility for callers that already hold a concrete grant but do
            # not have the original argument payload. The grant itself remains the
            # authority and claim_execution_grant still checks mission/program/target
            # and authorization status. New execution paths pass args and get the
            # stronger exact-operation binding above.
            grant_row=self.store.db.execute('SELECT action,operation_sha256 FROM execution_grants WHERE id=?',(grant_id,)).fetchone()
            if not grant_row or grant_row['action'] != 'execute' or not grant_row['operation_sha256']:
                raise ValueError('GRANT_OPERATION_MISMATCH')
            operation_sha256=str(grant_row['operation_sha256'])
        self.store.claim_execution_grant(attempt,self.scope_snapshot(mission),operation_sha256)
        return attempt

    def finish_attempt(self, attempt, result=None, error=''):
        payload = json.dumps(result if result is not None else {'error': error}, sort_keys=True, default=str)
        attempt.result_sha256 = hashlib.sha256(payload.encode()).hexdigest()
        result=result if isinstance(result,dict) else {}
        attempt.error = str(error or result.get('error') or '')
        if result.get('outcome_unknown'):
            attempt.status='unknown'
        elif result.get('cancelled'):
            attempt.status='cancelled'
        elif result.get('timed_out') or result.get('error')=='TIMEOUT':
            attempt.status='timed_out'
        elif error or result.get('ok') is not True or result.get('returncode',0) not in (None,0):
            attempt.status='failed'
            attempt.error=attempt.error or ('PROCESS_EXIT:'+str(result['returncode']) if result.get('returncode') else 'TOOL_REPORTED_FAILURE')
        else:
            attempt.status='completed'
        attempt.finished_at = time.time()
        self.store.update_execution_attempt(attempt)
        return attempt
