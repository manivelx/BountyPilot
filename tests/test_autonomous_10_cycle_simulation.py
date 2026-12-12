import asyncio, json

from app.store import Store
from app.events import EventBus
from app.scope import Scope
from app.policy import Policy
from app.engine import Engine


class SimModel:
    local_enabled = True
    last_provider = {'master': 'router', 'worker': 'local'}
    last_error = {}

    def __init__(self):
        self.master_plans = 0
        self.worker_calls = 0
        self.analysis_calls = 0
        self.prompts = []

    def clear_cancel(self, mid): pass
    def cancel(self, mid): pass
    def inference_verified(self, provider): return True

    async def complete(self, mid, messages, **kwargs):
        self.prompts.append((kwargs.get('operation'), messages[-1]['content']))
        role = kwargs.get('role')
        if role == 'master' and kwargs.get('operation') == 'planning':
            self.master_plans += 1
            cycle = int(kwargs.get('cycle') or self.master_plans)
            if cycle <= 25:
                program_definition = None
                if cycle == 1:
                    program_definition = {
                        'summary': 'Authorized DNS coverage for the stated target.',
                        'authorization_claims': [
                            {'kind': 'host', 'target': 'example.com', 'basis_quote': 'In Scope\nexample.com'}
                        ],
                        'ambiguities': []
                    }
                return json.dumps({
                    'continue_assessment': True,
                    'reason': f'cycle {cycle} has bounded work',
                    'decision_summary': f'Run the next bounded DNS coverage package for cycle {cycle}.',
                    'cycle_goal': f'DNS coverage cycle {cycle}',
                    'unresolved': [],
                    'coverage': [f'dns-cycle-{cycle}'],
                    'program_definition': program_definition or {
                        'summary': 'Continue using the persisted authorization contract.',
                        'authorization_claims': [],
                        'ambiguities': []
                    },
                    'tasks': [
                        {
                            'kind': 'dns', 'title': f'Authorized DNS {cycle}',
                            'objective': 'Resolve the authorized host.', 'target': 'example.com',
                            'priority': 1, 'allowed_tools': ['network.dns'], 'args': {},
                            'verification': 'Record the returned address.',
                            'worker_instructions': 'Resolve the target and return the exact result.',
                            'sequence': 1, 'stop_conditions': [], 'decision_points': []
                        },
                        {
                            'kind': 'dns', 'title': f'Unauthorized DNS {cycle}',
                            'objective': 'This must never execute.', 'target': 'evil.example.net',
                            'priority': 2, 'allowed_tools': ['network.dns'], 'args': {},
                            'verification': 'Never reached.', 'worker_instructions': 'Never execute.',
                            'sequence': 2, 'stop_conditions': [], 'decision_points': []
                        }
                    ]
                })
            return json.dumps({
                'continue_assessment': False,
                'reason': 'No additional bounded objective in this simulation.',
                'decision_summary': 'Challenge completion before stopping.',
                'cycle_goal': '', 'unresolved': [], 'coverage': ['25 cycles completed'],
                'program_definition': {'summary': 'Persisted contract.', 'authorization_claims': [], 'ambiguities': []},
                'tasks': []
            })
        if role == 'master' and kwargs.get('operation') == 'evidence_analysis':
            self.analysis_calls += 1
            return json.dumps({
                'run_summary': {
                    'objective': 'DNS coverage for the authorized host.',
                    'completed': 'Resolved example.com.',
                    'result': 'One authorized DNS result collected.',
                    'coverage_gained': [f'dns-cycle-{kwargs.get("cycle")}'],
                    'coverage_remaining': [],
                    'important_evidence_ids': [],
                    'worker_advisories': ['Keep the next package bounded to the stored scope.'],
                    'next_recommended_objectives': [f'Continue bounded cycle {kwargs.get("cycle")}'],
                    'status': 'complete'
                },
                'candidate_findings': []
            })
        if role == 'master' and kwargs.get('operation') == 'finding_verification':
            return '[]'
        if role == 'worker':
            self.worker_calls += 1
            payload = next(json.loads(m['content']) for m in messages if isinstance(m.get('content'), str) and 'work_package' in m['content'])
            task_id = payload['work_package'][0]['id']
            if self.worker_calls % 2 == 1:
                return json.dumps({
                    'status': 'continue',
                    'execution_summary': 'Started the authorized DNS package.',
                    'tool_calls': [{'task_id': task_id, 'tool': 'network.dns', 'args': {'host': 'example.com'}}],
                    'notes': 'Simulation result pending.',
                    'suggestions_for_master': ['Continue only with authorized coverage.']
                })
            return json.dumps({'status': 'completed', 'execution_summary': 'Completed the authorized DNS package.', 'tool_calls': [], 'suggestions_for_master': []})
        raise AssertionError(f'unexpected model operation: {kwargs}')


class SimTools:
    def __init__(self):
        self.calls = []

    def catalog(self):
        return [{'tool': 'network.dns', 'available': True, 'status': 'READY'}]

    async def call(self, mid, tool, args):
        self.calls.append((tool, dict(args)))
        return {'ok': True, 'host': args['host'], 'addresses': [f'203.0.113.{len(self.calls)}']}

    def summary(self, result):
        return {'host': result.get('host'), 'addresses': result.get('addresses')}



def test_full_autonomous_pipeline_survives_twenty_five_cycles_and_enforces_authorization(tmp_path):
    async def scenario():
        store = Store(str(tmp_path / 'twenty-five-cycle.sqlite'))
        bus = EventBus(store)
        policy = Policy(Scope('example.com'), {})
        tools = SimTools()
        model = SimModel()
        engine = Engine(store, bus, policy, tools, model)
        store.mission(
            id='twenty-five-cycle', name='Twenty Five Cycle Simulation', goal='bounded authorized DNS assessment',
            scope='example.com',
            config={'program_details': 'In Scope\nexample.com', 'network_scope': 'example.com', 'autopilot': True},
            state='BOOT'
        )
        await engine.run('twenty-five-cycle')
        return store, tools, model, engine

    store, tools, model, engine = asyncio.run(scenario())
    mission = store.get_mission('twenty-five-cycle')
    events = [x['type'] for x in store.events('twenty-five-cycle')]

    assert mission['state'] == 'WAITING_FOR_OPERATOR'
    assert store.getkv('twenty-five-cycle', 'cycle') >= 25
    assert len(store.getkv('twenty-five-cycle', 'run_summaries')) == 25
    assert len(store.evidence('twenty-five-cycle')) == 25
    assert len([x for x in store.tasks('twenty-five-cycle') if json.loads(x['data'])['status'] == 'done']) == 25
    assert len(tools.calls) == 25
    assert all(args['host'] == 'example.com' for _, args in tools.calls)

    decisions = store.getkv('twenty-five-cycle', 'authorization_decisions')
    assert len([x for x in decisions if x['status'] == 'requires_operator']) == 25
    assert any(x['reason'] == 'HOST_OUT_OF_SCOPE' for x in decisions if x['status'] == 'requires_operator')
    assert 'authorization.required' in events
    assert events.count('run.summary_ready') == 25
    assert events.count('cycle.completed') == 25
    assert 'autopilot.awaiting_operator' in events

    # The next planning context is intentionally bounded to recent summaries rather
    # than the complete run/evidence/event history.
    ctx = engine.master.compact_context('twenty-five-cycle', 26)
    assert len(ctx['run_summaries']) == 6
    assert len(ctx['evidence_manifest']) == 12
    assert ctx['briefing'] == ''
    assert ctx['briefing_reference']['chars'] > 0
    assert 'program_definition' in ctx
    assert model.analysis_calls == 25
    planning_prompts=[content for operation,content in model.prompts if operation=='planning']
    assert len(planning_prompts) >= 26
    assert '"raw"' not in planning_prompts[-1]
    assert 'run_summaries' in planning_prompts[-1]
    assert 'authorization_feedback' in planning_prompts[-1]
    assert 'rejected' in planning_prompts[-1]
    assert 'accepted' in planning_prompts[-1]
