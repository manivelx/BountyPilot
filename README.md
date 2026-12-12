# BountyPilot v13.0.1

<p align="center">
  <img src="web/bountypilot-logo.png" alt="BountyPilot" width="520">
</p>
<p align="center">
  <img src="https://img.shields.io/badge/runtime-Kali%20Linux-0b79b7?style=for-the-badge" alt="Kali Linux runtime">
  <img src="https://img.shields.io/badge/master-Model%20Router-0876cf?style=for-the-badge" alt="Model Router master">
  <img src="https://img.shields.io/badge/worker-Qwen3--14B-7b3fe4?style=for-the-badge" alt="Qwen worker">
  <img src="https://img.shields.io/badge/tests-Pytest%20%2B%20CI-20c997?style=for-the-badge" alt="261 tests passed">
</p>
<p align="center">
  <img src="https://img.shields.io/badge/python-3.10+-3776ab?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/framework-FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/frontend-vanilla%20JS-f7df1e?style=flat-square&logo=javascript&logoColor=black" alt="Vanilla JS frontend">
  <img src="https://img.shields.io/badge/theme-red%20%26%20white-d81b3f?style=flat-square" alt="Red and white theme">
  <img src="https://img.shields.io/badge/version-13.0.1-d81b3f?style=flat-square" alt="Version 13.0.1">
</p>

> **AI proposes. BountyPilot decides. Kali executes. Evidence proves.**

v12.0.0 is a ground-up visual rebuild of the frontend on a **Red & White** design system (light-first, with a genuinely distinct dark variant, not an inversion) plus a command palette, keyboard navigation, and a reworked Watchfloor terminal. See `docs/CHANGELOG.md` for the full history of how it got here.

## What BountyPilot is

BountyPilot is the authoritative control plane for an AI-assisted security assessment. It manages Programs, Missions, authorization, Work Packages, execution attempts, evidence, observations, findings, verification and reports.

The product is **Kali-first and Kali-only as a BountyPilot runtime**. Windows is not a supported BountyPilot runtime. If you use Windows on the host machine, it may provide the external LM Studio service that exposes Qwen3-14B to the Kali VM; the BountyPilot control plane and security-tool execution remain in Kali.

## What's new in v13.0.1 — five-screen UI backed by real APIs

v13 adds a new, additional interface (`web/v13.html`, served from the same backend) built
around five screens (Live, Needs You, Findings & Evidence, Plan, Rules & Setup) and four
drawers (Terminal, Chat, Event Log, Inspector), with every control calling a real backend
endpoint — no mock data, no fabricated state. The original v12 frontend (`web/index.html`,
described below) is unchanged and still fully supported; v13 does not replace it.

- **Program lifecycle**: create a program with zero missions (`POST /api/programs/bare`),
  reversible archive/restore, metadata-only editing — all additive, all tested.
- **Real-time status and queues**: a consolidated mission status endpoint (`/now`), a unified
  pending-decision queue (`/attention`), paginated findings/evidence with a real detail view.
- **Manual terminal override**: submits through the same authorization/scope/policy/audit
  pipeline every automated tool call goes through — not a separate, less-checked path.
- **Evidence redaction**: redacted by default in the browsing UI, with an explicit,
  audit-logged "Reveal" action for the real content a bug bounty report needs as proof.
- **Inspector**: real model-request trace, context bundles, and retrieved memory — not
  placeholder categories.

See `docs/V13-API-CONTRACTS.md` for full API contracts, architecture notes, security notes,
and setup/upgrade instructions, and `docs/CHANGELOG.md` for the complete history.

The underlying Python package (`app.__version__`) remains **12.0.2** — the v13 additions are
new routes and a new static page layered on top of it, not a rewrite of the engine,
orchestrator, or policy code, which are unchanged from v12.0.2. `GET /api/ui/contract`
reports the v13 UI/API contract version (`13.0.0`) separately from the package version.

## What's new in v12.0.2 — Mission Control

A structural redesign of the shell and the Watchfloor, not a reskin.

- **One status bar** replaces the five provider cards: mission name and state, a compact health strip (Master, Worker, Kali, Burp, HexStrike) and Autopilot / Continue / Stop.
- **Attention banner** appears only when something needs you — a pending operator decision, or the Master/Worker model being unavailable (previously the page said "No operator action required" while the mission was stuck waiting for a model).
- **Stage + rail:** the current Work Package, stepper and live terminal are one surface; Activity (merged Recent events + Command history, filterable) and Work Packages live in a single side rail.
- **KPI strip** replaces four mostly-empty cards; **Operator chat** is a dock panel instead of a permanent card.
- **Grouped sidebar** — Mission / Assessment / Evidence & reporting / System — with every destination listed once, `aria-current` on the active item, evidence/finding counts, and no duplicate "Current mission" card.
- **Timeline is now a real page**: full recorded history with search and Commands / Decisions / Issues filters. It was previously a byte-for-byte copy of the Watchfloor. The redundant Overview entry was removed from the sidebar (old links still resolve to the Watchfloor).

## What's new in v12.0.1

- **Memory contradiction supersession** — a new memory that shares a `contradiction_key` with different, still-active content in the same Program (or run) now retires the older one (`temporal_state='superseded'`, `valid_to` set, removed from full-text index). Identical content and a row's own re-upsert never supersede. This is the write side of what `retrieve()` already filtered.
- **Brand colour fixes** — all four logo files are recoloured from blue to the brand red; leftover blue in light-theme nav, avatar, sidebar, Watchfloor provider strip, terminal and Glass layer is gone; browser theme colour is red.
- **One icon system** — every unicode glyph icon (☰ ↻ × ▣ ◈ ☷ ◇ ⚑ ★ ☆ ● ✓ ✦) replaced with the SVG sprite, so stroke weight and colour match everywhere.
- **Navigation/UX** — opens the pinned (else latest) Program straight into its Watchfloor instead of an empty form; light-theme form fields are light; readable disabled buttons; Autopilot controls no longer clip; mobile header and provider grid fixed; visible keyboard focus.

## What's new in v12.0.0

- **Red & White design system** — rebuilt from the token level up, not a reskin. Brand red (navigation, primary actions, the logo) and status red (failed/error) are deliberately different hues so they never read as the same signal. Light is the default base; dark is a fully separate, tuned palette, switchable anytime from Settings & appearance.
- **Command palette** (`Ctrl`/`⌘` + `K`) — jump to any of the 15 views, or straight into a running Program, without touching the mouse. Type to filter, arrow keys to move, `Enter` to go.
- **Collapsible sidebar** — a rail toggle shrinks navigation to icon-only and back.
- **Watchfloor terminal, reworked** — defaults to a read-only live feed of what BountyPilot itself is executing (the actual day-to-day use of the panel). Manual command entry is a real capability — it runs directly on the Kali host — but now sits behind an explicit **Manual override** toggle instead of being open by default, for the moments it's actually needed (e.g. a mission stuck on `WAITING FOR MODEL`).
- **Cleanup**: removed a duplicated status label on every Task row, stopped showing a one-category "breakdown" bar that only restated a count, and clamped runaway Work Package titles to two lines instead of letting them collide with the layout underneath.

## Final runtime architecture

```text
Windows host (optional external model host)
+-- LM Studio
    +-- Qwen3-14B
            - OpenAI-compatible HTTP
            |
+-------------------------------------------------------------+
|                     KALI LINUX VM                            |
|                                                               |
|  BOUNTYPILOT                                                 |
|  +-- Authoritative Program / Mission state                   |
|  +-- Scope + authorization + execution grants                |
|  +-- Context Builder                                         |
|  +-- MASTER -> Microsoft Model Router                        |
|  +-- WORKER -> Qwen3-14B                                     |
|  +-- Work Packages                                           |
|  +-- Evidence / Findings / Verification                      |
|  +-- STOP / recovery                                         |
|  +-- Watchfloor / Execution / Casebook UI                    |
|                                                               |
|  Kali execution environment                                  |
|  +-- unrestricted terminal.exec command/tool choice          |
|  +-- Burp MCP                                                |
|  +-- HexStrike                                               |
+-------------------------------------------------------------+
```

### Authority model

| Component | Role | Authority |
|---|---|---|
| **BountyPilot** | Control plane | Authoritative |
| **Model Router** | MASTER inference | Proposes/analyzes; never authorizes |
| **Qwen3-14B** | WORKER inference | Executes bounded Work Packages; never authorizes |
| **Kali** | Executor | Runs admitted work |
| **Burp MCP** | Integration | Tool capability |
| **HexStrike** | Integration | Tool capability |

### Work Package loop

```text
BountyPilot state
      |
Context Builder
      |
MASTER / Model Router
      |
bounded Work Package
      |
BountyPilot admission + authorization
      |
Qwen3-14B WORKER
      |
Kali execution
      |
artifacts / observations / result
      |
BountyPilot persistence
      |
MASTER analyzes the meaningful result
      |
next Work Package / operator decision / finish
```

## Terminal policy — important

`terminal.exec` is **not** protected by a static command or tool allowlist.

BountyPilot does not reject a command because it is unfamiliar. Commands, scripts, pipes, interactive workflows and security tools remain available directly in the authorized Kali environment. The control plane records the command, authorization decision, process result and evidence while the shell itself runs on the current Kali VM.

Authorization is about target, action/effect, engagement scope, current authorization revision, and execution grant — not a fixed list of approved commands. If target/action authority is genuinely ambiguous, BountyPilot surfaces the ambiguity for operator clarification rather than inventing an automatic denial.

The Kali VM is the execution boundary. BountyPilot does not add a second runtime layer for terminal commands, which keeps RAM and startup overhead low on resource-constrained systems.

In the UI, the Watchfloor terminal defaults to a **read-only** view of exactly what's being executed; manual command entry lives behind the **Manual override** toggle in the terminal header — the capability above is unchanged, only its default visibility is.

## Memory and context

BountyPilot's database and evidence records are the source of truth. Memory is a source-linked context/retrieval layer, not another authority.

```text
Authoritative records + evidence
              |
     source-linked projections
              |
        Context Builder
          /        \
 MASTER context    WORKER context
          \        /
       Model inference
              |
      persisted result
```

Operational memory is isolated by `program_id`. Provider conversation state is only a continuation aid and is never the authoritative Mission state.

## UI

Fifteen views over the same authoritative state, organized as:

- **Program**: Overview, Authorization & scope, Missions, Program history
- **Current mission**: Watchfloor, Execution, Work Packages, Tasks, Decisions & activity, Evidence, Findings, Verification, Reports, Operator chat
- **Platform**: Models & tools

Watchfloor is the default landing view: Mission Progress, Current Work Package, Operator Attention, Recent Events, the Work Packages rail, the live Kali terminal, a command/attempt inspector, and an Evidence / Findings / Verification / Operator Chat strip underneath.

### Appearance system

Two base themes, switchable anytime, with an optional layer on top of either:

1. **Light** (default) — bright, high-contrast Red & White.
2. **Dark** — a genuinely separate palette tuned for the same brand red, not an inverted copy.

**Glass layer** — optional translucency/blur/depth, applies on top of either base without changing component geometry.

Density (compact/comfortable), sidebar width, and which Watchfloor panels are shown are all independently configurable in Settings & appearance and persist per browser.

## Requirements

- Kali Linux 2026.x or compatible modern Kali installation
- Python 3.10+
- `python3-venv`
- `curl`
- `/bin/bash` (required for the direct Kali terminal)
- Node.js is optional and only required for JavaScript syntax checks
- SQLite with FTS5 support
- Network access to Model Router if cloud MASTER inference is enabled
- Optional external LM Studio host reachable from Kali for Qwen3-14B (commonly a Windows VirtualBox host)
- Optional Burp MCP at `127.0.0.1:9876`
- Optional HexStrike at `127.0.0.1:8888`

## Quick start — Kali

```bash
cd ~/BountyPilot-v12.0.0

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
nano .env

./run_kali.sh
```

Open:

```text
http://127.0.0.1:8787
```

The launcher performs dependency fingerprinting, starts BountyPilot, waits for `/health`, and opens the local UI when `xdg-open` is available.

## Configuration

Copy `.env.example` to `.env`.

### MASTER — Model Router

```dotenv
AZURE_ENDPOINT=https://<your-resource>/openai/v1
AZURE_API_KEY=<your-key>
AZURE_DEPLOYMENT=model-router
```

### WORKER — Qwen3-14B

If LM Studio runs on the Windows host while BountyPilot runs in a Kali VM, use the Windows host address reachable from Kali, not `127.0.0.1`:

```dotenv
LOCAL_MODELS_ENABLED=true
LM_STUDIO_BASE_URL=http://10.0.0.1:1234/v1
LOCAL_MODEL_URL=http://10.0.0.1:1234/v1/chat/completions
LOCAL_MODEL=qwen/qwen3-14b
```

The exact host IP depends on the VirtualBox networking configuration. The local-model verify check sends Qwen3's own `/no_think` directive so a connectivity check never pays for a full reasoning pass.

### Integrations

```dotenv
BURP_MCP_URL=http://127.0.0.1:9876
HEXSTRIKE_MCP_URL=http://127.0.0.1:8888
# Optional overrides if HexStrike has a large tool catalog or is installed
# somewhere other than the Kali default path:
HEXSTRIKE_HEALTH_TIMEOUT=6
HEXSTRIKE_MCP_HANDSHAKE_TIMEOUT=20
HEXSTRIKE_MCP_CWD=
```

A service is only shown as ready/healthy when the corresponding probe actually verifies it.

## Health checks

```bash
curl http://127.0.0.1:8787/health
```

For a running Mission, use the Models & Tools screen to distinguish configured, reachable, ready, healthy, testing, unavailable, error, unknown and stale states — each with the actual diagnostic (not just a bare status word) when something isn't ready.

## Tests and validation

```bash
source venv/bin/activate
pytest -q
python -m compileall -q app
node --check web/app.js
bash -n run_kali.sh
```

The automated test suite is run by GitHub Actions on pushes and pull requests to `main`. Run `python -m pytest -q` locally for the current test count and results. Passing automated tests do **not** prove live Azure Model Router, Windows LM Studio/Qwen, Kali, Burp MCP or HexStrike connectivity; those require checks from the actual deployment environment.

## Repository layout

```text
BountyPilot-v12.0.0/
+-- app/                  # FastAPI control plane and domain services
+-- web/                  # Watchfloor UI, themes and branding assets
+-- tests/                # Regression and architecture tests
+-- docs/                 # Architecture, operations, migration docs, changelog
+-- .env.example          # Safe configuration template
+-- requirements.txt      # Python dependencies
+-- pytest.ini
+-- run_kali.sh           # Canonical Kali launcher
```

Runtime-generated files such as `data/`, virtual environments, caches, logs and SQLite test databases are intentionally excluded from the release ZIP.

## Security and execution invariants

- BountyPilot is the system of record.
- Program operational memory is isolated by `program_id`.
- Model output never grants authority by itself.
- Work Package dispatch is not completion.
- STOP is authoritative and durable.
- Unknown execution outcomes remain unknown until reconciled.
- Evidence is persisted independently of model interpretation.
- Findings are not automatically verified because a model is confident.
- No static command/tool allowlist is used for `terminal.exec`.
- Cross-program control-plane and evidence leakage is prohibited; terminal commands execute on the current Kali VM by explicit design.

## Troubleshooting

### BountyPilot will not start

```bash
./run_kali.sh
```

Read the launcher output and `data/bountypilot.log` if a dependency or readiness check fails.

### Qwen shows offline or verification is slow

1. Confirm LM Studio is running on the external model host, with the model loaded and its OpenAI-compatible server enabled.
2. From Kali, test the configured host address: `curl http://10.0.0.1:1234/v1/models`
3. Confirm `LOCAL_MODEL_URL` and `LOCAL_MODELS_ENABLED` in `.env`.
4. A slow first check is usually model dispatch/network latency, not generation volume — the verify call is capped at a few dozen tokens with thinking disabled.

### Model Router shows offline

Verify `AZURE_ENDPOINT`, `AZURE_API_KEY` and `AZURE_DEPLOYMENT`, then use **Test inference** in Models & Tools — a 4xx response now shows the provider's own error message, not just a status code.

### Burp MCP / HexStrike shows offline or "degraded"

Start the corresponding service inside Kali and verify the configured URL. Models & Tools shows the actual diagnostic (a captured stderr tail, a specific exception) rather than a bare status — read it before assuming it's a connectivity issue. BountyPilot deliberately reports unverified integrations as unavailable rather than guessing.

### STOP / recovery

STOP preserves Mission state, evidence and history. An uncertain process outcome is not silently rewritten as success or failure; reconcile it before continuing.

## Documentation

- `docs/CHANGELOG.md` — full release history
- `docs/V11-ARCHITECTURE.md`, `docs/V11-BUILD.md` — architecture and build notes
- `docs/CONTROLDesk-INTEGRATION-AUDIT.md` — UI prototype inventory and route map from the original ControlDesk integration pass

## License / project status

This repository is an active engineering build. Review the repository's licensing and third-party integration terms before redistribution.
