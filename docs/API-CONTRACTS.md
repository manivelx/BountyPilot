# BountyPilot 1.0.0 — API contracts, architecture notes, setup and security

This documents the API contracts used by the 1.0.0 five-screen/four-drawer UI. It does not
replace `docs/ARCHITECTURE.md` or `docs/UI-REFERENCE.md` — it covers only what is new.
See `docs/CHANGELOG.md` for the full narrative of what was built and why.

## 1. New endpoints (API contracts)

All endpoints below are additive. No existing previous route's request shape, response shape,
or side effects changed. Every route returns `{'error': 'MISSION_NOT_FOUND'}` or
`{'error': 'PROGRAM_NOT_FOUND'}` for an unknown id, consistent with existing v12 routes.

| Method & path | Request body | Response (key fields) | Notes |
|---|---|---|---|
| `POST /api/programs/bare` | `{name, platform?, program_url?, program_details, network_scope?, code_scope?, exclusions?, rules?, target?}` | `{ok, program_id, parsed_scope}` | Creates a program with **zero missions** — unlike `POST /api/programs`/`POST /api/missions`, which both create one unconditionally |
| `POST /api/programs/{pid}/archive` | — | `{ok, id, archived}` or `{ok:false, error}` | Errors: `PROGRAM_NOT_FOUND`, `ALREADY_ARCHIVED`, `MISSION_STILL_ACTIVE` (blocks while any mission is non-terminal — same policy as `DELETE`'s existing guard, but reversible) |
| `POST /api/programs/{pid}/restore` | — | `{ok, id, archived}` or `{ok:false, error}` | Errors: `PROGRAM_NOT_FOUND`, `NOT_ARCHIVED` |
| `PATCH /api/programs/{pid}` | `{name?, platform?, program_url?}` | `{ok, program}` | Rejects `network_scope`/`code_scope`/`exclusions`/`rules`/`rate_limit`/`forbidden_actions` with `USE_REVISIONS_ENDPOINT_FOR_SCOPE_FIELDS` — those stay exclusively versioned via the existing `/revisions` endpoint |
| `GET /api/programs?archived=0\|1` | — | Same shape as existing `GET /api/programs`, plus `archived_at`, `archived` per item | `archived=0` (default) excludes archived programs — identical behavior to pre-release for any caller that omits the param. `archived=1` lists **only** archived ones |
| `GET /api/missions/{mid}/attention` | — | `{mission_id, items:[{id, type, status, created_ts, related_wp_id, related_request_id, reason, payload, allowed_actions}], count}` | Read-model only. Resolving an item still goes through the existing, unchanged `/authorization/resolve` (`action`: `authorize`\|`reject`) and `/tool-install/resolve` (`action`: `approve`\|`reject`) |
| `GET /api/missions/{mid}/now` | — | `{mission_id, as_of_seq, mission_state, cycle, active, last_completed, freshness, wait_reason, is_clean_pause}` | Pure read model folding existing events + mission row |
| `GET /api/ui/contract` | — | `{version}` (currently `"1.0.0"`) | Decoupled from `app.__version__` (which reports the application version) |
| `GET /api/missions/{mid}/findings/page?after=&limit=` | — | `{mission_id, items:[{id, seq, ...redacted finding fields}], next_after, returned}` | `id` is the real, stable row id (fixed from an earlier version that only exposed `seq`) |
| `GET /api/missions/{mid}/evidence/page?after=&limit=` | — | Same shape as findings/page | **Redacted by default** — see Section 3 |
| `GET /api/missions/{mid}/evidence/{eid}/unredacted` | — | The full, unredacted evidence item | Explicit reveal only; emits `evidence.unredacted_reveal` for audit |
| `GET /api/missions/{mid}/events?after=&limit=&types=` | — | Same shape as existing `GET /api/missions/{mid}/events`, plus the new `types` filter | `types` is a comma-separated list; omitting it is identical to pre-1.0.0 behavior |

## 2. Architecture notes

- **No mission-engine or policy-engine changes.** `app/engine.py`, `app/orchestrator.py`,
  `app/domain.py`, `app/policy.py`, `app/authorization.py` are byte-identical to the previous internal baseline
  baseline (verifiable with `git diff 4877b2f -- app/engine.py app/orchestrator.py ...`).
- **`programs.archived_at` is a separate column from `programs.state`.** `programs.state` is
  actively overwritten by `update_program_run()` on every mission transition and could not
  safely represent "archived" — a program would silently un-archive on the next mission event.
- **Manual terminal execution is not a separate code path.** `POST /api/missions/{mid}/terminal`
  (pre-existing, unchanged) calls `eng.tools.call(mid, 'terminal.exec', args)` — the exact same
  function every automated tool call goes through. Wiring the v13 UI's Send button to this
  endpoint inherits scope checking, authorization evaluation, rate limiting, and audit event
  emission automatically; there is no bypass to maintain.
- **Evidence is deliberately unredacted at rest.** `app/tools.py`'s evidence-construction code
  stores the complete, raw tool output — a security researcher's bug bounty report needs the
  real HTTP response or token as proof. Section 3 covers how this is handled for the UI.
- **The `/findings/page` and `/evidence/page` `id` field is the real row identity.** An earlier
  version of these endpoints only exposed a rowid-based `seq`, so evidence_ids-based linking
  between a finding and its evidence could never have worked. Fixed; `id` always comes from the
  row's own `id` column and cannot be shadowed by a same-named key inside the JSON blob.
- **Event `seq` values are a single global `AUTOINCREMENT`, not per-mission.** Filtering by
  `mission=?` still gives a strictly increasing, gap-tolerant subsequence for any one mission
  (pagination and resync both rely only on that property), but `seq` numbers are not contiguous
  per mission and should be treated as opaque ordering cursors, not an event count.

## 3. Security notes for manual terminal execution and evidence redaction

**Manual terminal execution** (the "Manual override" checkbox in the Terminal drawer):
- Goes through the full, unmodified authorization pipeline (`app/authorization.py`'s
  `evaluate()`): scope checking (`policy.check`), a `stop_requested` check, an
  `execution_attempts` audit row, and a `tool.policy` audit event — exactly like an automated
  tool call. A command targeting a host outside the program's scope is rejected with
  `HOST_OUT_OF_SCOPE` and creates a pending authorization item visible in Needs You, not
  executed silently and not retried automatically.
- The command text itself is redacted in the audit event (`'[REDACTED; retained in
  program-scoped execution evidence]'`) — the full command is still recoverable from the
  evidence record for legitimate audit purposes, but never appears unredacted in the live
  `tool.policy` event stream.
- Automated terminal output (the default, read-only view) is unaffected by manual override —
  the checkbox only reveals the input box; it does not change how automated events render.

**Evidence redaction** — the resolved design (Section "Architecture notes" above explains why
evidence storage itself stays unredacted):
- `GET .../evidence/page` and finding-linked evidence in the Findings & Evidence screen are
  redacted by default via `redact_value()` (the same function already used for context bundles
  and tool-call policy events).
- `GET .../evidence/{eid}/unredacted` is a separate, explicit endpoint. It is never called
  automatically by the UI — only by the operator's deliberate "Reveal" action — and every call
  emits an `evidence.unredacted_reveal` audit event.
- `GET .../report` and `GET .../evidence/{eid}/file` (both pre-existing, unchanged) continue to
  serve full-fidelity content, consistent with their existing purpose of producing a complete,
  submittable bug bounty report.

## 4. Setup and upgrade instructions

No database migration step is required beyond the app's existing startup `init()` check.
Upgrading an existing v12.0.2 deployment in place:

1. Back up the existing SQLite database file (copy it; `init()` only adds columns/tables,
   never drops or rewrites existing data, but a backup costs nothing).
2. Deploy the updated `app/` package. On first startup, `init()` will add the new
   `programs.archived_at` column via `ALTER TABLE` (same pattern already used for
   `missions.program_id` in the existing codebase) — existing rows get `archived_at = NULL`
   (i.e., not archived), which is the correct default.
3. The v12 frontend (`web/index.html`) is unaffected and continues to work unchanged. The v13
   frontend (`web/1.0.0.html`) is a new, additional static file served from the same `/static`
   mount — visiting `/static/v13.html` instead of `/static/index.html` is the only difference.
4. Copy `.env.example` to `.env` and fill in real credentials if not already configured
   (reconstructed in this release from the actual `os.getenv()` calls in `app/*.py`).
5. Run `python3 -m pytest` — expect all tests passing with the same count reported in
   `docs/CHANGELOG.md`'s v13 entries.

## 5. Known, explicitly out-of-scope items

- **Verification status is not joined per-finding.** `verification_records` links to
  `assertion_id`, not to a finding id, and there is no schema-level join between the two. The
  Findings & Evidence screen states this plainly rather than fabricating a match; verification
  data is shown at the mission level instead (from `GET .../assurance`).
- **Model-host (Windows/LM Studio) memory metrics**: no existing code path reaches a model host
  at all; not implemented, since there is nothing to reliably implement against from this
  codebase alone.
- **Real Burp MCP / HexStrike / Azure Model Router / Kali / LM Studio connectivity** is outside
  what any sandboxed verification of this codebase can reach. Everything in this document was
  verified against the real FastAPI/SQLite backend itself, running locally.
