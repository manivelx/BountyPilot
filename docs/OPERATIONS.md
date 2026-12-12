# BountyPilot v13 Operations — Kali Runtime

## Supported runtime

BountyPilot is **Kali Linux only as a runtime/control-plane deployment**. This is unchanged
by the v13 additions — no new runtime dependency was introduced; v13 is new routes and a new
static page served by the same FastAPI process.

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

- v12 frontend (unchanged): `http://127.0.0.1:8787/static/index.html` (also the default `/`)
- v13 frontend (new, additive): `http://127.0.0.1:8787/static/v13.html`

## Validate an install

```bash
python3 -m pytest -q
```

Expect all tests passing (see `docs/CHANGELOG.md` for the exact count as of the current
release). Two tests in `tests/test_mcp_client.py` spawn real subprocesses and read a
`BOUNTYPILOT_TEST_MCP_TIMEOUT` environment variable (seconds, default `8`) for how long to
wait for a healthy subprocess to respond — raise it if your environment is slow to schedule
new Python processes. A genuinely broken subprocess is still reported promptly regardless of
this value (see `docs/V13-API-CONTRACTS.md`).

## Upgrading an existing v12.0.2 install to v13

No destructive migration. Back up your database file, deploy the updated `app/` and `web/`
directories, and restart — the one new column (`programs.archived_at`) is added automatically
on first startup via the same additive `ALTER TABLE` pattern already used for
`missions.program_id`. Full detail in `docs/V13-API-CONTRACTS.md`, Section 4.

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
