# Future Rust Re-architecture Plan

**Status:** ON HOLD — planning only  
**Current product baseline:** BountyPilot v12.0.2 (Python / FastAPI)  
**Target repository:** `manivelx/BountyPilot`  
**Plan location:** `plans/future/rust-rearchitecture/`  
**Implementation authorization:** Not granted by this document

> This document records a possible future evolution of BountyPilot. It does not authorize a rewrite, create a Rust implementation commitment, or change the current Python product direction. The current Python/FastAPI system remains the active implementation until a separate decision explicitly approves migration.

---

## 1. Executive intent

Evaluate a gradual move of selected BountyPilot core responsibilities to Rust when evidence demonstrates a meaningful benefit in reliability, concurrency, resource control, maintainability, or deployment.

The goal is **not** to rewrite BountyPilot merely because Rust is available. The goal is to improve the system while preserving its useful behaviour, integrations, operator workflows, evidence history, and model flexibility.

The future design should aim for:

- Predictable mission and task lifecycle behaviour.
- Reliable cancellation, timeout handling, recovery, and process supervision.
- Safe concurrency and controlled resource consumption.
- Clear boundaries between model reasoning, policy decisions, and tool execution.
- Replaceable model providers and tool integrations.
- Traceable evidence and reproducible findings.
- A maintainable codebase appropriate for a small, focused development team.

## 2. Current decisions and constraints

The following are planning assumptions based on the current BountyPilot direction. They must be revalidated against the source repository and measured deployment before implementation.

| Area | Current direction |
|---|---|
| Active backend | Python / FastAPI |
| Current deployment | Windows host with Kali Linux VM |
| Local model | Hosted on Windows, currently through a local inference runtime |
| Model roles | MASTER (Model Router) and WORKER (local model such as Qwen) |
| Security execution | Kali environment, security tools and integrations |
| Current UI work | Separate redesign; do not couple it to a Rust migration |
| Future Rust approach | Incremental and evidence-driven |
| Architecture style | Start with a modular monolith; avoid premature microservices |
| Data compatibility | Preserve existing mission, program, evidence and history data |
| Status | Future work only; no implementation until approved |

The current deployment and model choices may change independently of this plan. Rust must not hard-code a particular provider, model, UI framework, or inference server.

## 3. Why not rewrite now?

A language rewrite is not itself a performance optimisation. BountyPilot's observed resource use must be separated into:

1. Model weights and inference runtime memory.
2. Context length and KV-cache memory.
3. Kali VM allocation and guest operating-system overhead.
4. Browser, Burp, scanners, and other tool processes.
5. Backend process memory and CPU.
6. Queued work, retained logs, and frontend rendering.

The model and security tools are likely to dominate many workloads. A Rust rewrite may improve specific backend properties, but it should not be assumed to materially reduce total system RAM or model inference latency.

Before selecting a Rust component, collect repeatable Python baseline measurements under representative workloads. Compare equivalent behaviour, workload, concurrency, and hardware.

## 4. Goals

### 4.1 Functional goals

- Preserve existing mission lifecycle and operator controls.
- Preserve MASTER / WORKER separation.
- Keep model providers replaceable through adapters.
- Keep security tools and MCP integrations replaceable through adapters.
- Preserve scope and authorization enforcement outside model prompts.
- Preserve source-linked evidence, findings, reports, and audit history.
- Support multiple bounded jobs with explicit concurrency and resource limits.
- Provide reliable stop, cancel, timeout, retry, and recovery behaviour.
- Maintain compatibility with the separately redesigned UI through a versioned API.

### 4.2 Reliability goals

- Explicit state transitions rather than implicit status changes.
- Durable state updates for important mission and execution transitions.
- Idempotency or duplicate-execution protection where operations may be retried.
- Clear handling of unknown outcomes after process, network, or model failures.
- Process supervision with bounded lifetime and output handling.
- Structured logs and trace identifiers across model requests and tool executions.
- Database migration, backup, restore, and rollback procedures.
- No silent loss of evidence or operator decisions.

### 4.3 Security goals

- Model output is untrusted input, not an authorization decision.
- Scope and program authorization are enforced by the control plane and execution boundary.
- Execution identity, target scope, working directory, environment, and resource limits are explicit.
- High-impact destructive operations follow policy and authorization requirements.
- The BountyPilot installation, credentials, and host environment are protected from unintended modification.
- Tool output and retrieved web content cannot change policy or grant permissions.
- Audit records identify who or what requested, authorized, and executed an action.

This plan does **not** propose a blanket command allowlist. It also does not propose unrestricted authority. The future execution design should preserve flexible security-tool use while enforcing scope, environment boundaries, resource limits, and risk-based safeguards.

## 5. Non-goals

The future Rust effort should not automatically:

- Rewrite every Python file.
- Reimplement Nmap, Burp Suite, browsers, scanners, or other mature tools.
- Reimplement an LLM inference engine.
- Create a separate microservice for every logical module.
- Add a third LLM as a mandatory dependency.
- Replace the current UI as part of the backend migration.
- Change model strategy solely to justify a rewrite.
- Break compatibility with existing data without a tested migration.
- Add abstractions without a concrete requirement and testable benefit.

## 6. Candidate target architecture

Start as one Rust application with clear internal module boundaries. Split into separate processes or services only when deployment, isolation, scaling, or fault-containment evidence requires it.

Proposed logical components:

| Component | Responsibility |
|---|---|
| Application/API | HTTP API, authentication boundary, UI-facing contracts |
| Mission domain | Mission lifecycle, state transitions, operator decisions |
| Orchestrator | MASTER / WORKER coordination and mission progression |
| Model gateway | Provider adapters, request identity, timeouts, retries, capability metadata |
| Work scheduler | Bounded jobs, dependencies, concurrency and resource budgets |
| Policy layer | Program scope, authorization, exclusions and risk decisions |
| Execution supervisor | Start, monitor, cancel and reap external processes |
| Tool adapters | MCP, HTTP, JSON-RPC and local process integrations |
| Context and memory | Assemble relevant, provenance-aware context from authoritative records |
| Evidence and findings | Artifact provenance, observation lifecycle and verification status |
| Persistence | Database transactions, migrations, backups and recovery |
| Observability | Structured logs, metrics, traces and audit events |

These are logical responsibilities, not a requirement to create twelve crates or services. The initial implementation may use a small number of crates or modules. Split only when ownership, testing, dependency management, or isolation clearly benefits.

### 6.1 Model interaction

Retain the conceptual roles:

- **MASTER:** proposes strategy, decomposes work, interprets observations, and recommends next steps.
- **WORKER:** performs bounded operational tasks and reports tool observations.
- **BountyPilot:** owns state, scope, authorization, scheduling, execution admission, persistence, and audit.
- **Verifier:** deterministic checks of evidence and finding requirements; optional model review may be considered later.

The MASTER and WORKER are not security boundaries. Neither may grant itself permission, expand scope, or directly mutate authoritative policy.

Model adapters should record, where available, provider, resolved model identity, inference configuration, request ID, timing, token usage, and failure details. Capability claims should be validated through configuration and runtime checks rather than assumed from a model name.

### 6.2 Execution lifecycle

A proposed job lifecycle:

1. A model or operator proposes work.
2. BountyPilot validates the request structure and mission context.
3. Policy evaluates program authorization, target scope, exclusions, and action risk.
4. The scheduler admits the job only when dependencies and resource budgets permit.
5. The execution supervisor starts the selected tool adapter in the intended Kali environment.
6. Output, exit status, timing, and generated artifacts are collected.
7. Evidence is persisted with provenance and execution identity.
8. Verification evaluates observations independently of model confidence.
9. The orchestrator updates mission state and requests the next decision when appropriate.

Every execution should have a stable ID and traceable relationship to its mission, work package, authorization decision, model request, process, and evidence.

## 7. Migration strategy

Migration must be incremental. The existing Python implementation remains the behavioural reference until a replacement component passes parity and acceptance tests.

### Phase 0 — Hold and preserve the current product

**Status: Current phase**

- Continue improving BountyPilot in Python / FastAPI.
- Complete the current UI redesign independently.
- Establish GitHub source control and automated test execution.
- Keep this plan as documentation only.
- Do not create a parallel Rust implementation yet.

**Exit gate:** the current product has a reproducible source baseline, documented behaviour, and repeatable tests.

### Phase 1 — Baseline and architecture discovery

When migration is reconsidered:

- Inspect the then-current repository, not only old ZIP snapshots.
- Map actual runtime modules, dependencies, APIs, database schema, and background tasks.
- Identify critical mission and execution workflows.
- Measure backend memory, CPU, latency, concurrency, and failure recovery.
- Measure model, VM, browser, and tool resource use separately.
- Identify concrete Python pain points and rank them by impact.
- Record current API and persistence contracts.

**Exit gate:** a written baseline identifies specific problems Rust is expected to solve and defines comparable measurements.

### Phase 2 — Rust feasibility spike

Select one isolated component with a clear interface and measurable risk or reliability benefit. The execution supervisor/broker is a candidate, not a predetermined choice.

The spike must demonstrate:

- Stable process start and termination.
- Cancellation and timeout correctness.
- Bounded stdout/stderr collection.
- Exit status and signal reporting.
- No orphaned child processes after cancellation or shutdown.
- Safe handling of malformed input and unexpected process exits.
- Integration with the existing Python control plane through a documented protocol.
- Reproducible builds and automated tests.

Do not migrate mission state, memory, persistence, and orchestration simultaneously.

**Exit gate:** the spike demonstrates a meaningful benefit and passes parity, reliability, and integration tests. Otherwise, stop and retain Python.

### Phase 3 — Define stable contracts

Before migrating further, define and version:

- Mission and Work Package schemas.
- Model request and response envelopes.
- Tool invocation and result envelopes.
- Authorization decision records.
- Execution lifecycle events.
- Evidence and finding records.
- Error codes, cancellation semantics, and timeout behaviour.
- UI-facing API and live-event contracts.

Contracts must describe behaviour, not merely serialize current internal Python objects.

**Exit gate:** contract tests can run against both the Python implementation and the Rust candidate.

### Phase 4 — Incremental component migration

For each selected component:

1. Write behaviour and acceptance tests against the Python implementation.
2. Implement the Rust equivalent behind the same contract.
3. Run contract, integration, failure-injection, and regression tests.
4. Compare resource use and latency under equivalent workloads.
5. Run in a controlled test environment.
6. Provide a rollback path to the Python implementation.
7. Migrate only after explicit review and approval.

Do not run two implementations against the same authoritative state unless ownership and duplicate execution are explicitly prevented.

### Phase 5 — Operational validation

Validate the combined system on the intended Windows + Kali VM deployment:

- Model host disconnection and recovery.
- Kali VM restart and shutdown.
- Model timeout, malformed response, and provider errors.
- Tool crash, hang, and partial output.
- Operator cancellation during execution.
- Backend crash during state transitions.
- Database lock, disk-full, and migration failure.
- Duplicate request and retry behaviour.
- Scope changes and excluded targets.
- High concurrency and low-memory operation.
- Evidence integrity after interruption.

**Exit gate:** no unresolved critical data-integrity, authorization, process-lifecycle, or recovery failures.

### Phase 6 — Release decision

A Rust component may become the default only after:

- Functional parity is demonstrated.
- Reliability acceptance criteria pass.
- Security review passes.
- Performance/resource measurements justify the change.
- Migration and rollback are documented.
- Operator workflows remain intact.
- The release is reviewed and explicitly approved.

A full backend replacement is a separate decision and is not implied by migrating one component.

## 8. Technology candidates

These are candidates to evaluate at implementation time, not frozen dependencies.

| Need | Candidate |
|---|---|
| Language | Stable Rust toolchain |
| Async runtime | Tokio |
| HTTP server | Axum |
| Serialization | Serde |
| Database | Retain SQLite initially if workload remains single-instance |
| Database access | SQLx or a simpler suitable alternative after evaluation |
| Logging/tracing | tracing ecosystem |
| Model integration | HTTP adapters using provider-compatible APIs |
| Tool integration | MCP, JSON-RPC, HTTP and supervised process adapters |
| UI integration | Existing versioned HTTP and live-event contracts |

Avoid adding dependencies until the requirement, maintenance status, platform compatibility, and security implications are understood.

## 9. Testing and quality requirements

Every migrated component should have:

- Unit tests for domain behaviour.
- Contract tests against the existing interface.
- Integration tests with real process or service boundaries where practical.
- Failure-injection tests for timeouts, crashes, malformed data, and cancellation.
- Regression tests for existing BountyPilot workflows.
- Security tests for authorization and scope enforcement.
- Resource and performance measurements.
- Build and lint checks in GitHub Actions.

CI success must not be confused with live integration success. Mocked model and tool tests are useful but do not prove that the real model host, Kali VM, Burp MCP, or external tools are operational.

## 10. Measurement and acceptance criteria

Do not set arbitrary performance targets before collecting the baseline. Record the following for each candidate component:

| Measure | Comparison requirement |
|---|---|
| Resident memory | Same workload and concurrency |
| CPU usage | Same workload and host |
| Request/task latency | Include median and tail latency |
| Throughput | Same job mix and limits |
| Cancellation latency | Confirm process termination |
| Recovery correctness | No lost or duplicated authoritative work |
| Evidence integrity | All artifacts remain linked and retrievable |
| Failure rate | Same fault-injection scenarios |
| Operational complexity | Build, deployment, debugging and maintenance effort |

A Rust migration should proceed only when it improves an important measured property without unacceptable regressions elsewhere.

## 11. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Rewrite consumes time without product benefit | Require baseline and a narrow feasibility spike |
| Behaviour diverges from Python | Contract tests and regression fixtures |
| Migration corrupts or loses history | Backups, migration rehearsal, checksums and rollback |
| Two runtimes execute the same task | Explicit ownership and idempotency |
| Rust adds maintenance burden | Keep the number of crates and dependencies small |
| Model latency dominates perceived performance | Measure model, tool, VM, and backend time separately |
| UI and backend become coupled | Versioned API and event contracts |
| Security checks are bypassed by model output | Enforce policy outside model prompts |
| Resource usage increases due to parallelism | Explicit global and per-job budgets |

## 12. Approval checklist

Rust migration must remain on hold until the project owner explicitly approves a new implementation phase.

- [ ] Current Python baseline is reproducible.
- [ ] Current UI redesign is complete enough to define stable contracts.
- [ ] GitHub source and CI are established.
- [ ] Critical workflows and database behaviour are documented.
- [ ] Runtime profiling identifies a concrete problem.
- [ ] Rust feasibility spike has a defined scope.
- [ ] Python/Rust contract tests are available.
- [ ] Security and recovery requirements are testable.
- [ ] Resource and performance comparisons are recorded.
- [ ] Rollback is demonstrated.
- [ ] Migration decision is explicitly approved.

## 13. Decision record

**Decision:** Defer the Rust rewrite. Continue active development in Python / FastAPI.

**Reason:** The current evidence does not establish that a full Rust rewrite would improve BountyPilot's overall performance or resource consumption enough to justify the cost and migration risk. Model inference, context memory, VM allocation, browser automation, and security tools must be measured separately.

**Future direction:** Consider a narrow Rust component first if profiling demonstrates a concrete benefit. Expand only through measured, reversible migrations.

**Revisit when:** the current build is stable, the UI/API contract is established, GitHub CI is available, and profiling identifies a component whose reliability, concurrency, or resource behaviour warrants replacement.

**Owner approval required:** Yes.

---

*This is a future implementation plan, not a current sprint commitment. No Rust code, dependency migration, backend rewrite, or production behaviour change is authorized by this document.*
