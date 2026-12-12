# BountyPilot UI/UX

## Current direction

The current interface is organized around **Program → Mission → execution → evidence**. The operator can review authorization before execution, follow durable Mission events, and distinguish candidate findings from verification records. Astra6's design direction keeps BountyPilot as the system of record and uses explicit status, evidence and operator controls instead of model-brand decoration.

The 11.0 UI work was incomplete in the supplied source: navigation referenced renderers that were absent and no page interaction bindings were present. The continuation restores those working surfaces using the existing FastAPI contracts and the shared dark/light theme tokens.

## Product surfaces

- **Operator chat** — guidance and status discussion for the selected Mission.
- **Execution** — a bounded, ordered view of recent persisted/live events, with expandable command, output and safe event details. The complete event history remains in SQLite.
- **Decisions & activity** — recent operator decisions and notable persisted Mission events; the full event history remains in SQLite.
- **Overview** — Mission objective, scope summary, Work Package progress and latest operational decision.
- **Tasks** — durable work units for the selected Mission.
- **Evidence** — authoritative raw evidence and hashes.
- **Findings** — candidate/verified findings.
- **Authorization & scope** — original briefing, scope, exclusions and actionable pending operator decisions.
- **Verification** — read-only tabs for persisted authorization, attempts, investigations, coverage, observations, assertions, verification and decision records.
- **Reports** — Markdown preview and Markdown, HTML and JSON report endpoints.
- **Program history** — Programs and their latest Mission state.
- **Models & Tools** — provider configuration/reachability/inference states, Test inference controls, Burp/HexStrike health, tool availability, usage and safe request metadata.

Evidence is rendered as escaped text; screenshots use the mission-scoped evidence route. The terminal remains a full shell capability, with target authorization enforced by the backend. It is available from Execution and does not use a static command catalog as a permission boundary.

## Incomplete v11 semantics

The UI exposes assurance records that the API currently persists. It does not imply that every mission path creates observations, assertions or verification records, and it does not add immutable report snapshots. These remain backend increments. STOP status is reported from observed Mission state/events and should not be presented as confirmed process termination before cancellation is observed.

## Live execution stream

The stream is WebSocket-driven and replay-safe:

1. Connect to the run stream.
2. Subscribe before replaying missed events.
3. Replay persisted events after the last sequence.
4. Append new events immediately.
5. Merge replay and live delivery by persisted sequence so an event is shown once.
6. Reconnect with a generation guard if the socket closes.
7. Use a watchdog to recover from a stale connection.
8. Keep the visible DOM bounded while preserving the complete event history in SQLite.

Execution renders model, tool and output events as individual timeline entries. No raw model reasoning or secret fields are rendered. Authorization and installation requests remain in the operator review surfaces.

## Visual rules

- Program identity is text/status based; reusable program logos are not assumed.
- Master and Qwen have distinct model marks because they represent stable product roles.
- Long task names, targets, URLs and tool names must wrap inside their containers.
- Loading indicators must remain visible and animated during asynchronous page loads.
- Status, warnings and errors use consistent badges rather than unstyled text.
- Dense operational data is grouped into cards and expandable details.
