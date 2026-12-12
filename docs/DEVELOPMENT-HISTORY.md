# BountyPilot changelog

History of released changes, newest first. See `README.md` for the current architecture and setup.

### v13.0.1 Frontend completion: real terminal, pagination, findings detail, Inspector, evidence redaction
- Terminal drawer: manual override now actually submits to the existing, unmodified `POST /api/missions/{mid}/terminal`, which already routes through the real authorization/scope/policy/audit pipeline (`eng.tools.call`) — confirmed by reading the route before wiring it, not assumed. Added Enter-key and Send-button submission, pending/error states, and real accept/reject behavior (behaviorally tested both ways, including a genuine out-of-scope rejection that surfaces in `/attention`).
- Event log: real `after=` cursor pagination with a "Load older" control, de-duplicated by seq, filters via the existing `types=` param, and honest disconnected/empty states (no invented activity, no advancing timers without a real event).
- Findings & Evidence: replaced raw-JSON rendering with a real severity/confidence/status list and a detail view showing summary and linked evidence, resolved via `evidence_ids`.
- **Found and fixed a real backend bug** while wiring this: `/findings/page` and `/evidence/page` never exposed each row's actual `id` column (only a rowid-based `seq`), so id-based linking could never have worked. Fixed, with a regression test confirming a same-named `id` key inside a JSON blob can't shadow the real row id.
- **Found and resolved a real design tension, not a simple bug**: evidence is deliberately stored unredacted at rest (a bug bounty report needs the real proof — see the existing `tools.py` comment), so blanket redaction would break the tool's purpose. Resolved by redacting the interactive browsing endpoint by default, with a new, explicit, separately-audit-logged `GET .../evidence/{eid}/unredacted` reveal endpoint and a matching "Reveal" UI action — never a client-side toggle on data already in the browser.
- Inspector: replaced the three partly-fabricated categories (prompts/raw-output/summaries, only one of which was real) with three real, confirmed-existing endpoints: model-request trace (`/model-requests`), context bundles (`/contexts`, via the mission snapshot), and retrieved memory (`/memory`).
- Verification: the Findings screen now states plainly, instead of silently joining, that this schema links `verification_records` to `assertion_id`, not to individual findings — a real data-model gap, reported rather than faked with an invented join.
- Removed the "prototype, mock data only" label; replaced with a real version string fetched from `GET /api/ui/contract`.
- 11 new behavioral tests this round (manual terminal accept/reject, event pairing in `/now`, attention edge cases, pagination boundary clamping, the id-shadowing fix, evidence redaction/reveal) — full suite 259/259 passing, 0 regressions.
- Live-verified against a real running instance with real seeded data across all 5 screens and all 4 drawers; the id-shadowing bug and the evidence-redaction gap were both caught by this live testing, not by code review alone.

### v13.0.0 UI backend integration (program lifecycle, read models, redaction fix)
- Added genuinely program-only creation (`POST /api/programs/bare`): existing `POST /api/programs` and `POST /api/missions` both create a mission unconditionally, so neither could create a bare program. Both existing routes are unchanged.
- Added reversible program archive/restore (`POST /api/programs/{pid}/archive|restore`), backed by a new, separate `programs.archived_at` column — not the existing `programs.state` column, which is actively overwritten by `update_program_run()` on every mission transition and would have silently un-archived a program on the next mission event.
- Added metadata-only program editing (`PATCH /api/programs/{pid}`, name/platform/program_url); scope fields remain versioned exclusively through the existing `/revisions` endpoint.
- Added `GET /api/missions/{mid}/attention`, a read-model aggregator over the existing authorization/tool-install pending-decision data; resolving still goes through the existing, unchanged `/authorization/resolve` and `/tool-install/resolve` endpoints.
- Added `GET /api/missions/{mid}/now` (consolidated mission state for a UI status strip) and `GET /api/ui/contract` (UI/backend version check).
- Added paginated `GET /api/missions/{mid}/findings/page` and `/evidence/page`, and an additive `types=` filter on the existing `GET /api/missions/{mid}/events`.
- Confirmed no new "mission draft" endpoint was needed: `POST /api/programs/{pid}/run` with `autopilot:false` already creates a non-executing `BOOT` mission with a full scope snapshot, and the existing `POST /api/missions/{mid}/run` already starts it.
- Confirmed no new Pause endpoint was needed: the existing autopilot-off mechanism already pauses at the next safe cycle boundary with evidence preserved and resumes idempotently (see the pre-existing `test_autopilot_off_pauses_at_cycle_boundary_after_current_work_package`). Only addition: the existing `wait_reason` field is now surfaced through `/now` so the UI can distinguish a clean pause from a genuine operator-decision wait.
- **Fixed a pre-existing redaction bug**: `_SECRET_ASSIGNMENT` ran before `_BEARER` and consumed the literal word "Bearer" from lines like `Authorization: Bearer <token>`, which removed the exact text `_BEARER` needed to match — so the real token survived unredacted. Reordered the two passes; this fixes every existing call site, not just new code.
- **Closed the one confirmed redaction gap**: raw `tool.output.text` (captured stdout/stderr) is now passed through `redact_value`, matching the redaction already applied to the command that produced it.
- Added `web/v13.html`: the frozen v13 five-screen/four-drawer UI wired to the real backend above, served same-origin via the existing `/static` mount (no new CORS surface introduced). The original `web/index.html` (v12 frontend) is completely untouched.
- 17 new behavioral tests (not source-string matches); full suite 247/248 passing — the one failure (`test_env_example_contains_reference_endpoints`) is pre-existing and unrelated (a missing `.env.example` file not included in the source this work started from), confirmed present before any change in this entry.
- Verified end-to-end against a real, locally running instance of this backend with real SQLite persistence (program-only creation, mission draft creation, Live/Needs You real data, archive/restore policy enforcement). Not verified: real Windows LM Studio, Azure Model Router, Kali, Burp MCP, or HexStrike connectivity, nor the Findings/Plan/Rules screens' remaining tabs beyond what the behavioral tests above cover — this sandbox has no path to any of that infrastructure, consistent with how prior releases in this changelog have noted the same limitation.


### v11.0.15 verification efficiency and diagnostics
- Local model verification no longer burns its token budget on hidden reasoning: the verify call now disables Qwen3 thinking (`chat_template_kwargs.enable_thinking=false`), cutting a worst-case 512-token check down to a few tokens, so the default verify budget was lowered from 512 to 48.
- Verification (an actual completion, not just a reachability check) now runs only at application start and when the Refresh button is pressed - the previous 30s-to-5min background retry loop is gone, so an unattended session no longer spends local GPU time or Azure tokens in the background.
- Fixed HexStrike MCP's stdio bridge always launching from a hardcoded `/home/kali/hexstrike-ai` working directory regardless of `HEXSTRIKE_MCP_COMMAND`; it now derives the working directory from the configured command (override with `HEXSTRIKE_MCP_CWD`).
- Fixed the Models & Tools panel silently dropping the real failure reason (e.g. `LOCAL_MODEL_NOT_LOADED`, a captured HexStrike stderr traceback) behind a generic status string; the actual diagnostic is now shown.
- Verified end-to-end against local fake LM Studio and HexStrike servers standing in for infrastructure this sandbox cannot reach (real Windows LM Studio, Azure Model Router, Kali, HexStrike) - see `docs/` for what remains to be confirmed on the user's own machine. Added 2 regression tests (221 total, all passing).

### v11.0.14 final release hardening
- Fixed a first-run appearance migration bug that could overwrite a previously saved legacy Glass theme preference.
- Bumped application and static-asset cache versions consistently to v11.0.14.
- Removed generated test/report artifacts from the distribution; the report directory is recreated by runtime output and ships empty.
- Added regression coverage for the appearance migration and clean distribution state.
- Revalidated the existing API/UI contracts and the complete automated suite. Live Azure, Windows LM Studio, Burp MCP, and HexStrike integrations still require testing on the user's machine; no remote connectivity is claimed by this package.


### v11.0.11 UI/UX, Autopilot and integration diagnostics
- Removed duplicate header event handlers so Connections and Operator controls have a single click-binding path.
- HexStrike MCP stdio now exposes bounded startup stderr and actionable process/timeout/command diagnostics; protocol-version retries are limited to actual version mismatch.
- Local model and Model Router inference tests return bounded exception details for easier diagnosis.
- Added a global, persisted Mission Autopilot toggle; disabling it pauses after the current Work Package, while STOP remains separate.
- Added a backend-sourced Memory & Retrieval status panel to Models & Tools.
- Added `docs/V11.0.11-AUDIT.md` with the UI/backend mapping, verified changes, and remaining live-integration/backend work.

> v11.0.11 preserves the existing control-plane architecture. Automated tests do not claim live verification of the user's Windows LM Studio, Azure credentials, Burp MCP or Kali HexStrike installation.

<p align="center">
  <img src="web/bountypilot-logo.png" alt="BountyPilot" width="520">
</p>

<p align="center">
  <strong>Kali-first, evidence-driven AI security assessment control plane</strong><br>
  <sub>BountyPilot owns authority - Model Router is MASTER - Qwen3-14B is WORKER - Kali executes</sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/runtime-Kali%20Linux-0b79b7?style=for-the-badge" alt="Kali Linux runtime">
  <img src="https://img.shields.io/badge/master-Model%20Router-0876cf?style=for-the-badge" alt="Model Router master">
  <img src="https://img.shields.io/badge/worker-Qwen3--14B-7b3fe4?style=for-the-badge" alt="Qwen worker">
  <img src="https://img.shields.io/badge/tests-221%20passed-20c997?style=for-the-badge" alt="221 tests passed">
</p>
<p align="center">
  <img src="https://img.shields.io/badge/python-3.10+-3776ab?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/framework-FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/frontend-vanilla%20JS-f7df1e?style=flat-square&logo=javascript&logoColor=black" alt="Vanilla JS frontend">
  <img src="https://img.shields.io/badge/version-12.0.0-blue?style=flat-square" alt="Version 12.0.0">
</p>

> **AI proposes. BountyPilot decides. Kali executes. Evidence proves.**


## v11.0.14 direct Kali terminal and Watchfloor UI refinement

This release integrates the compact ControlDesk/BountyPilot visual system into the real BountyPilot frontend rather than shipping a disconnected mock UI. The Watchfloor is viewport-aware, execution remains terminal-dominant, typography is synchronized with grid density, and the UI reads provider/runtime state from the existing BountyPilot API and WebSocket lifecycle.

Key UX cleanup:
- one primary Program navigation path; New Program is available directly in the Program sidebar and from Program history
- Work Packages and Tasks are distinct views over the same persisted task model
- Connections now opens Models / Tools / Runtime tabs backed by live health/runtime state
- provider status remains separate from detailed Models & Tools configuration
- mission state, evidence, findings, verification and STOP/CONTINUE remain backend-authoritative
- Dark, White and optional Glass layer remain layout-compatible
- desktop sizing is optimized around 1536×1024 and scales to larger/smaller viewports without shrinking typography to fit

