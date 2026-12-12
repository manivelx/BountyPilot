from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any
import time, uuid

class AssertionStatus(str, Enum):
    HYPOTHESIS='hypothesis'
    CLAIM='claim'
    UNCERTAIN='uncertain'
    CONTRADICTED='contradicted'
    VERIFIED='verified'
    REJECTED='rejected'

class GrantStatus(str, Enum):
    ISSUED='issued'
    CONSUMED='consumed'
    EXPIRED='expired'
    REVOKED='revoked'

class VerificationStatus(str, Enum):
    PENDING='pending'
    VERIFIED='verified'
    INCONCLUSIVE='inconclusive'
    REJECTED='rejected'

@dataclass
class ScopeRevision:
    program_id: str
    network_scope: str = ''
    code_scope: str = ''
    exclusions: str = ''
    basis: str = ''
    version: int = 1
    status: str = 'active'
    id: str = field(default_factory=lambda: 'scope-' + uuid.uuid4().hex[:12])
    created_at: float = field(default_factory=time.time)
    rules: str = ''
    rate_limit: str = ''
    forbidden_actions: str = ''
    briefing: str = ''
    config: dict = field(default_factory=dict)

@dataclass
class AuthorizationRecord:
    program_id: str
    mission_id: str
    action: str
    target: str
    status: str
    reason: str
    proposal_id: str = ''
    basis: str = ''
    id: str = field(default_factory=lambda: 'auth-' + uuid.uuid4().hex[:12])
    created_at: float = field(default_factory=time.time)
    resolved_at: float | None = None

@dataclass
class ExecutionGrant:
    authorization_id: str
    program_id: str
    mission_id: str
    action: str
    target: str
    scope_snapshot: dict = field(default_factory=dict)
    expires_at: float | None = None
    status: str = GrantStatus.ISSUED.value
    id: str = field(default_factory=lambda: 'grant-' + uuid.uuid4().hex[:12])
    issued_at: float = field(default_factory=time.time)
    operation_sha256: str = ''

@dataclass
class ExecutionAttempt:
    program_id: str
    mission_id: str
    operation: str
    target: str = ''
    task_id: str = ''
    grant_id: str = ''
    status: str = 'started'
    result_sha256: str = ''
    error: str = ''
    id: str = field(default_factory=lambda: 'attempt-' + uuid.uuid4().hex[:12])
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None

@dataclass
class Investigation:
    program_id: str
    mission_id: str
    question: str
    status: str = 'open'
    id: str = field(default_factory=lambda: 'inv-' + uuid.uuid4().hex[:12])
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

@dataclass
class CoverageItem:
    program_id: str
    mission_id: str
    title: str
    status: str = 'open'
    investigation_id: str = ''
    task_id: str = ''
    id: str = field(default_factory=lambda: 'coverage-' + uuid.uuid4().hex[:12])
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

@dataclass
class Observation:
    program_id: str
    mission_id: str
    statement: str
    source_ids: list[str] = field(default_factory=list)
    id: str = field(default_factory=lambda: 'obs-' + uuid.uuid4().hex[:12])
    created_at: float = field(default_factory=time.time)
    observed_at: float | None = None
    recorded_at: float | None = None
    source_revision: str = ''
    scope_revision: str = ''
    authorization_revision: str = ''
    revalidate_after: float | None = None
    supersedes_id: str = ''
    retracts_id: str = ''
    contradiction_key: str = ''
    temporal_state: str = 'active'
    valid_to: float | None = None

@dataclass
class Assertion:
    program_id: str
    mission_id: str
    proposition: str
    status: str = AssertionStatus.HYPOTHESIS.value
    supporting_observation_ids: list[str] = field(default_factory=list)
    contradicting_observation_ids: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    id: str = field(default_factory=lambda: 'assert-' + uuid.uuid4().hex[:12])
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

@dataclass
class VerificationRecord:
    program_id: str
    mission_id: str
    assertion_id: str
    profile: dict = field(default_factory=dict)
    status: str = VerificationStatus.PENDING.value
    reason: str = ''
    evidence_ids: list[str] = field(default_factory=list)
    id: str = field(default_factory=lambda: 'verify-' + uuid.uuid4().hex[:12])
    created_at: float = field(default_factory=time.time)

@dataclass
class DecisionRecord:
    program_id: str
    mission_id: str
    decision: str
    rationale: str = ''
    inputs: dict = field(default_factory=dict)
    alternatives: list[str] = field(default_factory=list)
    id: str = field(default_factory=lambda: 'decision-' + uuid.uuid4().hex[:12])
    created_at: float = field(default_factory=time.time)

def as_record(obj: Any) -> dict:
    return asdict(obj) if hasattr(obj, '__dataclass_fields__') else dict(obj)
