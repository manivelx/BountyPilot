from dataclasses import dataclass

@dataclass(frozen=True)
class LocalAgent:
    name: str
    model: str
    purpose: str
    system_prompt: str
    max_tokens: int|None = None

AGENTS=(LocalAgent(
    "worker",
    "Qwen3-14B",
    "Executes detailed Model Router work packages and returns operational observations and suggestions.",
    "Follow the Master work package. You may reason about how to execute the assigned package and may propose useful next actions to the Master, but do not become the mission-level planner or expand authorization.",
),)
BY_NAME={a.name:a for a in AGENTS}
def catalog(): return [{"name":a.name,"model":a.model,"purpose":a.purpose,"max_tokens":a.max_tokens} for a in AGENTS]
