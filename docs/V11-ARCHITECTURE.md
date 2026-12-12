# BountyPilot v11 Architecture

## Product boundary

BountyPilot is a locally authoritative, evidence-driven authorized security assessment platform. It owns Program authority, Missions, investigations, execution records, evidence, verification and reports. Model providers and tool integrations are replaceable.

## Core boundaries

- **Program** — persistent engagement and isolation boundary.
- **Mission** — durable assessment run.
- **Investigation** — a security question, not a chat transcript.
- **Task / Experiment** — durable work specification.
- **ExecutionAttempt** — external-effect/retry accounting.
- **AuthorizationRecord / ExecutionGrant** — target authorization and short-lived delegated permission.
- **Artifact / Observation / Assertion** — evidence chain.
- **VerificationRecord** — explicit verification decision.
- **Finding / Report** — reportable outputs.

## AI authority

Models generate proposals and analysis. They do not create permission. The BountyPilot authorization service re-checks target authorization before execution and records the resulting decision.

## Operator escalation

When an operation cannot be proven to belong to the current authorization boundary, BountyPilot records `requires_operator` and pauses. It does not silently discard the action or silently expand the scope. Operator authorization remains explicit.

## Unrestricted terminal

There is intentionally no static tool or command allowlist/denylist. `terminal.exec` remains an arbitrary Kali shell interface. The target-only policy protects the engagement boundary without turning the product into a tool catalog gate.

## Inference

The provider-neutral gateway supports:

1. Model Router as the MASTER inference provider.
2. Qwen3-14B through LM Studio as the WORKER inference provider.

Astra is not a BountyPilot runtime provider. It may be used separately for architecture/review work.

## Persistence

v11 is additive over the existing SQLite/WAL deployment. New tables are initialized automatically. PostgreSQL remains a future production option rather than an immediate migration requirement.

## UI strategy

Existing Programs/Missions/Execution/Activity/Tasks/Evidence/Findings/Reports/Models & Tools remain. A read-only Verification UI now inspects the v11 assurance API records. Its presence does not mean every mission path creates or verifies every entity; lifecycle wiring and immutable report snapshots remain deferred until their semantics are stable.


## Product separation

BountyPilot v11 intentionally excludes Forge. Codex + Astra are used to build and review BountyPilot; they are not runtime dependencies. Future Forge work remains separate and may reuse existing Codex/MCP/LM Studio capabilities after BountyPilot is stable.
