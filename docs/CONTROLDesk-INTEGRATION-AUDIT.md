# ControlDesk / Claude UI integration audit — v11.0.14

## Objective
Treat `BountyPilot_ControlDesk_UI.html` as the visual and interaction reference, not as a production frontend to copy verbatim. Its 194 KB single-file prototype contains a strong 13-screen operations-workbench direction, but also hard-coded demo data, fictional service health, fake actions, and a version/configuration model that does not match this BountyPilot codebase. The production frontend must adopt the useful information architecture and customization concepts while binding every control to the current FastAPI contract and persisted mission/program data.

## Baseline verified in the supplied ControlDesk HTML

The prototype defines mission screens for Watchfloor, Execution, Tasks, Evidence, Findings, Verification, Reports, Decisions, and Models & Tools; program screens for Overview, Missions, Work Packages, Tasks, Findings, Verification, Reports, Decisions, Evidence, Models & Tools, Authorization & Scope, and Appearance & Settings. It includes an Operator profile, Program History navigation, appearance controls, sidebar position/density, and multiple screen panels. It also hard-codes a Northstar program, mission M-024, WP-07, task/evidence/finding counts, provider latency, dates, and a `PROVIDERS` list where Qwen and HexStrike are marked Ready. These values are prototype data, not acceptable production state.

## Existing BountyPilot backend contracts to preserve

| Feature | Production source / action | Integration rule |
|---|---|---|
| Programs and history | `GET /api/programs`, `POST /api/programs`, `GET /api/programs/{pid}`, `POST /api/programs/{pid}/pin`, `DELETE /api/programs/{pid}` | Program identity and history come from the database; never render a fixed Northstar record. |
| Program revisions and mission launch | `POST /api/programs/{pid}/revisions`, `POST /api/programs/{pid}/run` | Show persisted revision/scope and actual launch result. |
| Missions | `GET /api/missions`, `GET /api/missions/{mid}`, `POST /api/missions`, `POST /api/missions/{mid}/run`, `POST /api/missions/{mid}/cancel` | State must reflect engine state; STOP remains visible and authoritative. |
| Autopilot | `POST /api/missions/{mid}/autopilot` | Persisted setting; disabling pauses at the cycle boundary, not a visual-only toggle. Continue remains explicit. |
| Execution / terminal | `POST /api/missions/{mid}/terminal`, `GET /api/missions/{mid}/events`, `WS /ws/{mid}` | Mission-scoped events; terminal is not restricted to a hard-coded command list. Authorization remains target/action/scope based. |
| Work Packages and Tasks | `GET /api/missions/{mid}` snapshot fields `work_packages` and `tasks` | Distinct domain objects/views. Selecting a package opens a dossier with actual contract, admission, result, and evidence. |
| Decisions / authorization | `POST /api/missions/{mid}/authorization/resolve`, current mission events and scope/config | Approval/rejection must submit a real backend action; never use toast-only approval. |
| Evidence and files | mission snapshot, evidence records, `GET /api/missions/{mid}/evidence/{eid}/file` | Raw artifacts and provenance remain authoritative. Do not invent evidence uploads or screenshots. |
| Findings / assurance | `GET /api/missions/{mid}/assurance` and mission snapshot | Distinguish findings from verification; preserve contradictory evidence. |
| Reports | `GET /api/missions/{mid}/report`, `/report/download`, `/report/html`, `/report/json`, `/report/files` | Export links must use actual mission IDs and real endpoints. Scheduled/frozen reports need backend support before appearing as functional features. |
| Model/Router diagnostics | `GET /api/system/overview`, `/api/system/integrations`, `/api/models/health`, `POST /api/models/test`, `GET /api/models/usage`, `/api/missions/{mid}/model-requests` | Configured, reachable, inference verified, offline, degraded, stale and unknown are different states. |
| Tools/runtime | `GET /api/system/tools`, `/api/runtime/status`, `/api/system/health`, `/api/system/database` | REST health is not MCP readiness. Missing optional binaries are per-tool state, not proof that the bridge is broken. |
| Program memory | `GET /api/missions/{mid}/memory`, `GET /api/knowledge` and existing knowledge lifecycle routes | Enforce `program_id` isolation; raw evidence remains source of truth. |

## Claude prototype controls that must not ship as fake functionality

- Provider cards with fixed latency/Ready values: replace with the live overview/integration/runtime payloads and last-verified timestamps.
- Fake quick-action toasts such as screenshot capture, add evidence/note/subtask, edit finding, verify finding, approve/reject, validate scope, or tool actions: wire to a real route/domain operation or explicitly disable/label as not implemented until a safe API exists.
- Scheduled reports, share links, notifications, session timeout, retention/cleanup, API access, backup controls and update checks: these do not become functional merely because the prototype renders toggles. Implement backend persistence/permissions and tests before exposing as active controls.
- Fixed user identity, Northstar target, dates, task/evidence/finding counts, event times and sample terminal output: remove from runtime screens or keep only in a clearly marked demo mode that cannot be confused with a live mission.
- Prototype version `v10.32 + Forge 0.1.1`, localhost:8080 API, `/opt/controldesk` paths and generic SQLite claims: do not carry into BountyPilot; use real build metadata/configuration only.
- `Stop all` must not be added as a global action unless the backend implements an explicit, audited multi-mission cancellation contract. Current mission STOP remains scoped to the selected mission.

## UX gaps from the planned BountyPilot design

1. **Operator-customizable workbench**: save layout preset, compact/expanded navigation, visible context/metrics/runtime strip, panel arrangement and per-screen visibility. Keep preferences local to the operator/browser unless a real account preference API is introduced. This release implements initial workspace presets and visibility preferences; drag/drop per-panel ordering and named profiles remain future work.
2. **Execution-first hierarchy**: active Work Package dossier, Proposal → Admission → Execution → Result → Evidence timeline, live terminal/event output, and Operator Attention must remain primary. Don't turn Watchfloor into generic KPI cards.
3. **Identity and truthfulness**: MASTER is the Model Router, WORKER is Qwen3-14B via LM Studio, Kali is the executor, Burp and HexStrike are separate integrations. No logo can imply readiness without verified backend state.
4. **Navigation and route consistency**: Program Overview / Authorization & Scope / Missions / Program History are program-level. Watchfloor / Execution / Work Packages / Tasks / Decisions / Evidence / Findings / Verification / Reports are mission-level. Models & Tools is platform-level. Avoid duplicate or dead navigation items.
5. **Casebook/provenance**: Artifact → Observation → Assertion → Finding → Verification must be navigable with provenance. Contradictory records are retained. Report snapshots are not described as immutable until implemented.
6. **Responsive operation**: preserve STOP, authorization warnings and current execution state on narrow screens; collapse navigation to a contextual drawer, keep terminal full-width when active, and move inspectors to a drawer/bottom sheet.
7. **Accessibility/performance**: keyboard navigation, visible focus, accessible labels, reduced motion, event batching without dropping persisted events, and bounded rendered history.

## Current implementation in v11.0.13

- Added operator workspace presets: Balanced, Focus, and Wide.
- Added persistent per-browser controls for mission context, summary metrics, runtime indicators, and compact navigation.
- Added reset-to-default for workspace layout preferences.
- Workspace customization is explicitly presentation-only and does not modify mission state, scope, authorization, or engine policy.
- The current production UI remains connected to the existing API routes. This is an incremental integration release, not a claim that every prototype screen/control has been ported.

## Build plan and acceptance gates

### Phase 0 — freeze/reference and inventory
- Keep the current production UI as rollback baseline.
- Keep the Claude HTML as design reference; enumerate every screen/control and tag it `mapped`, `needs backend`, `unsupported`, or `prototype-only`.
- Capture baseline screenshots and record current API/WebSocket contracts.

### Phase 1 — shell, navigation, operator preferences
- Adopt the ControlDesk visual language incrementally without introducing a second app/runtime.
- Implement configurable operator layout and responsive navigation.
- Acceptance: preferences survive reload, work on narrow screens, and never alter execution authority.

### Phase 2 — live Watchfloor and Execution
- Bind each visual to the selected program/mission, active Work Package/task, persisted events, terminal results, and evidence records.
- Verify STOP, Continue, Autopilot pause/resume, reconnect/replay, and unknown outcomes.

### Phase 3 — Casebook and Decisions
- Complete evidence/provenance links and actionable decision routes.
- No model-generated assertion is presented as raw evidence; preserve contradictory evidence.

### Phase 4 — Models, Tools, Runtime
- Display provider identity and distinct configured/reachable/inference-verified/MCP-ready states.
- Test LM Studio chat and embeddings, Azure Router inference, HexStrike REST, MCP `tools/list`, and a harmless tool call in the actual user's environment.

### Phase 5 — Reports and advanced settings
- Implement real report scheduling/snapshots, notifications, retention, backup, API settings only when their backend persistence and authorization are defined.
- Hide or disable unsupported controls instead of simulating success.

### Phase 6 — validation
- API contract tests for each control, browser-level screenshots for desktop/tablet/mobile, keyboard/accessibility checks, long-event-stream profiling, and rollback test.

### Phase 2 implementation increment — v11.0.13

- Added independent Watchfloor visibility preferences for the current Work Package dossier, Operator Attention, recent events, terminal workspace, and evidence/findings support panels.
- Preferences are stored in browser localStorage, applied as presentation-only CSS state, and can be reset with the existing workspace reset control.
- When the terminal panel is hidden, the remaining Watchfloor grid reflows instead of leaving an empty terminal column; narrow viewport rules remain in place.
- These preferences do not change the selected mission, terminal authorization, runtime execution, STOP, or Autopilot semantics.
- Automated tests verify each setting has a control, persistence key, and corresponding layout behavior.

### Screen/control mapping status

| Claude ControlDesk screen/control | Current BountyPilot mapping | Status / gap
|---|---|---|
| Watchfloor | `renderCoverage()` from the selected mission snapshot, persisted events, evidence, findings, and system indicator cache | Mapped; operator panel visibility now customizable.
| Execution / terminal | `renderExecution()` and `POST /api/missions/{mid}/terminal` | Mapped; live host verification still required.
| Work Packages / Tasks | Mission snapshot `work_packages` and `tasks`; Work Package dossier modal | Mapped; keep as distinct entities.
| Decisions / Authorization | `renderGovernance()` and `/authorization/resolve` | Mapped; no toast-only decisions allowed.
| Evidence / Findings / Verification | mission evidence/findings and `/assurance` | Partially mapped; full Artifact → Observation → Assertion → Finding → Verification provenance and contradictory-evidence UX remain follow-up work.
| Reports | real Markdown, HTML, JSON report endpoints | Mapped; frozen immutable report snapshots and scheduling need backend work.
| Models & Tools | system overview, integrations, tools, runtime, model health/test and usage endpoints | Mapped; provider state must be live and distinguish REST from MCP readiness.
| Appearance / operator preferences | browser-local theme, density, motion, layout and visibility settings | Partially mapped; named profiles, drag/drop panel ordering and per-account sync remain future work.
| Program History | `/api/programs`, pin/delete, active mission links | Mapped; use persisted program records, not prototype fixtures.
| Claude prototype quick actions/settings | No route/domain action for some prototype buttons (e.g. screenshot capture, report scheduling, backup/retention controls) | Unsupported until a real backend contract exists; must be hidden/disabled rather than simulated.

## Known live integration boundary

Automated tests can validate code paths and contracts, but cannot establish that Windows LM Studio, Azure credentials, Burp MCP, or the user's installed HexStrike MCP process is reachable. HexStrike REST health and MCP stdio/tool discovery must remain separate diagnostic facts; Qwen endpoint reachability and successful inference must remain separate facts.
