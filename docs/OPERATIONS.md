# BountyPilot 1.0.0 Operations — Kali Runtime

## Supported runtime

BountyPilot is **Kali Linux only as a runtime/control-plane deployment**. This is unchanged
by the 1.0.0 release — the new operator interface and API routes are served by the same FastAPI process.

A Windows machine may be the VirtualBox host and may optionally run LM Studio for Qwen3-14B. That Windows machine is an external model host, not a BountyPilot runtime.

## Start

```bash
cd ~/BountyPilot
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
./run_kali.sh
```

Default URL: `http://127.0.0.1:8787`

- Current 1.0.0 operator interface: `http://127.0.0.1:8787/` (also available at `/static/workbench.html`)
- Legacy interface: `http://127.0.0.1:8787/static/index.html`

## Validate an install

```bash
python3 -m pytest -q
```

Expect all tests passing (see `docs/CHANGELOG.md` for the exact count as of the current
release). Two tests in `tests/test_mcp_client.py` spawn real subprocesses and read a
`BOUNTYPILOT_TEST_MCP_TIMEOUT` environment variable (seconds, default `8`) for how long to
wait for a healthy subprocess to respond — raise it if your environment is slow to schedule
new Python processes. A genuinely broken subprocess is still reported promptly regardless of
this value (see `docs/API-CONTRACTS.md`).

## First-time installation

For a fresh 1.0.0 installation, follow the Quick Start in `README.md`. When an existing development database is opened, the additive `programs.archived_at` column is created automatically on first startup. This uses the same additive migration approach as the existing `missions.program_id` column. See `docs/API-CONTRACTS.md`, Section 4.

## Data

SQLite is the default source of truth. `DB_PATH` can point to another location. Runtime logs and generated data are created under `data/` during local development and are excluded from release archives.

## External Qwen host

When LM Studio runs on a Windows VirtualBox host, expose its OpenAI-compatible API to the Kali VM and configure the reachable host address in `.env`:

```dotenv
LOCAL_MODELS_ENABLED=true
LOCAL_MODEL_URL=http://<windows-host-reachable-from-kali>:1234/v1/chat/completions
LOCAL_MODEL=qwen/qwen3-14b
```

Do not use `127.0.0.1` for the Windows-hosted model from inside the Kali VM.

## Model Router

Model Router is the BountyPilot MASTER. Configure the Azure/Foundry OpenAI-compatible endpoint and deployment in `.env`.

## Integrations

Default local endpoints:

- Burp MCP: `http://127.0.0.1:9876`
- HexStrike: `http://127.0.0.1:8888`

BountyPilot reports service state truthfully. A configured URL is not equivalent to a verified ready service.

## Terminal

`terminal.exec` remains unrestricted in command/tool choice directly on the current Kali VM after BountyPilot authorization. Authorization concerns target/action/scope/engagement authority. There is no static command allowlist.

## Health

```bash
curl http://127.0.0.1:8787/health
```

## Stop

Use the UI **STOP** control for a Mission. The launcher process itself can be stopped with `Ctrl+C`.

## Validation

```bash
pytest -q
python -m compileall -q app
node --check web/app.js
bash -n run_kali.sh
```
