# BountyPilot changelog

This repository begins its public release history at **1.0.0**. Earlier internal development snapshots are not treated as public releases; their engineering notes are preserved in [DEVELOPMENT-HISTORY.md](DEVELOPMENT-HISTORY.md).

## 1.0.0 — Initial public release

First public release of BountyPilot.

### Operator experience
- Five primary screens: Live, Needs You, Findings & Evidence, Plan, Rules & Setup.
- Four operator drawers: Terminal, Chat, Event Log, Inspector.
- Operator-facing controls are connected to backend state and APIs; no fabricated mission activity is presented as real.

### Program and mission management
- Program-only creation without automatically creating a mission.
- Program metadata editing and reversible archive/restore.
- Mission status read model and unified operator-attention queue.
- Existing authorization, scope revision and mission lifecycle paths remain authoritative.

### Execution and security
- Manual terminal requests use the same authorization, scope, policy and audit pipeline as other tool executions.
- Evidence browsing is redacted by default; explicit unredacted reveal is separately audited.
- Findings, evidence and event history support pagination.
- Inspector surfaces model-request traces, context bundles and retrieved memory from backend records.

### Runtime and integrations
- Python / FastAPI control plane running in Kali Linux.
- MASTER inference through the configured Model Router.
- WORKER inference through a compatible local model endpoint such as LM Studio/Qwen.
- Optional Burp MCP and HexStrike integrations.
- SQLite-backed authoritative mission, evidence and audit records.

### Validation boundary
The release includes automated behavioral tests and a GitHub Actions workflow. A successful source publication or CI run does not by itself prove live connectivity to Azure, LM Studio, Kali security tools, Burp MCP or HexStrike. Those integrations must be validated in the deployment environment.
