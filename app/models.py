from dataclasses import dataclass, field, asdict
from enum import Enum
import time, uuid

class State(str, Enum):
    BOOT='BOOT'; PREFLIGHT='PREFLIGHT'; SCOPE_VALIDATION='SCOPE_VALIDATION'; PLANNING='PLANNING';
    TASK_READY='TASK_READY'; POLICY_CHECK='POLICY_CHECK'; EXECUTING='EXECUTING'; OBSERVING='OBSERVING';
    EVIDENCE_PROCESSING='EVIDENCE_PROCESSING'; FINDING_ANALYSIS='FINDING_ANALYSIS'; TASK_GENERATION='TASK_GENERATION';
    REPLANNING='REPLANNING'; VERIFYING='VERIFYING'; REPORT_READY='REPORT_READY'; COMPLETED='COMPLETED';
    FAILED='FAILED'; CANCELLED='CANCELLED'; RECOVERY='RECOVERY'; RATE_LIMITED='RATE_LIMITED'; TOOL_ERROR='TOOL_ERROR'; WAITING_FOR_MASTER='WAITING_FOR_MASTER'; WAITING_FOR_OPERATOR='WAITING_FOR_OPERATOR'

@dataclass
class MissionConfig:
    platform: str = 'Generic'
    program_url: str = ''
    rules: str = ''
    network_scope: str = ''
    code_scope: str = ''
    exclusions: str = ''
    rate_limit: str = 'conservative'
    forbidden_actions: str = ''
    autopilot: bool = True

@dataclass
class Task:
    kind: str
    title: str
    target: str=''
    priority: int=50
    id: str=field(default_factory=lambda:uuid.uuid4().hex[:10])
    status: str='queued'
    attempts: int=0
    max_attempts: int|None=None
    budget_seconds: int=120
    depends_on: list=field(default_factory=list)
    provider: str='auto'
    result_summary: dict=field(default_factory=dict)
    created_at: float=field(default_factory=time.time)
    updated_at: float=field(default_factory=time.time)

@dataclass
class Evidence:
    kind: str
    source: str
    content: str
    sha256: str
    metadata: dict=field(default_factory=dict)
    id: str=field(default_factory=lambda:uuid.uuid4().hex[:10])
    created_at: float=field(default_factory=time.time)

@dataclass
class Finding:
    title: str
    severity: str
    confidence: float
    asset: str
    summary: str
    impact: str
    remediation: str
    evidence_ids: list=field(default_factory=list)
    status: str='candidate'
    id: str=field(default_factory=lambda:uuid.uuid4().hex[:10])
    created_at: float=field(default_factory=time.time)

@dataclass
class Specialist:
    name: str
    purpose: str
    provider: str='local'
    enabled: bool=True
    max_tokens: int|None=None
