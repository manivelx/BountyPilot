# BountyPilot 10.29 architecture

> **v13 note:** program/mission backend read models, archive/restore, and the manual terminal + evidence-redaction design are documented separately in `docs/V13-API-CONTRACTS.md` — this file is unmodified otherwise.

```text
User briefing
     |
     v
Deterministic briefing parser
     |
     v
Model Router (MASTER)
     |
     | program interpretation + bounded Work Package
     v
BountyPilot authorization gate
     |
     | accept/reject each concrete task
     v
Local Qwen3-14B (WORKER)
     |
     v
BountyPilot policy / scope enforcement
     |
     +---- Kali native tools
     +---- Burp MCP
     +---- HexStrike
     |
     v
Persistent evidence store
     |
     v
Model Router review / verification
     |
     +---- next planned/adaptive cycle
     +---- completion proposal -> operator confirmation
     \\---- verified finding -> report
```

The initial briefing is the source for the Master assessment plan. The Master can adapt the plan from evidence, coverage and unresolved questions, but it cannot expand authorization. Qwen executes only objectives assigned by the Master. Python remains the deterministic control plane and authorization boundary.

A Master `continue_assessment=false` response is a recommendation, not an automatic completion command. If no executable objective is returned, BountyPilot performs an explicit completion challenge. If the Master still cannot produce a justified authorized objective, the mission enters `WAITING_FOR_OPERATOR` rather than falsely reporting completion. The operator can continue planning or stop and generate the report.

Autopilot terminates automatically only when a finding has been verified, or when the operator explicitly stops/cancels the mission. There is no BountyPilot-imposed cycle limit, model output-token limit, or context-character limit. The underlying provider can still enforce its own context/token/service limits, and engagement-specific authorization/rate rules remain authoritative.

Raw tool output and evidence are persisted. The Master receives compact hierarchical memory for planning rather than the complete historical event/evidence dump. Newly observed raw evidence is still supplied losslessly to the dedicated Master analysis pass.

## Authorization gate

The Master is intelligent but is not the authorization authority. On the first planning pass it may return a `program_definition` containing authorization claims. Each claim must include an exact quote from the original briefing. BountyPilot checks those claims against the deterministic parsed scope and stores the result.

Every concrete Master task is then checked again against `Policy`/`Scope` before a Worker task is created. A rejected task never reaches Qwen, Burp, HexStrike, Kali, or another physical tool. Rejected proposals are persisted as authorization feedback so the Master can re-plan. If the same fully rejected proposal is repeated, BountyPilot enters `WAITING_FOR_OPERATOR` for human review instead of executing it.

`WAITING_FOR_OPERATOR` means the autonomous controller has reached a decision boundary that cannot be safely resolved from the stored authorization/rules alone. The operator is the human user controlling BountyPilot; the state is not a second AI authority.

## Hierarchical run memory

Each Work Package records its hash, Worker execution summary, advisories, raw evidence IDs and Master analysis. The same Master evidence-analysis call emits a compact `run_summary`. Planning normally receives the recent Run Summaries, current coverage, findings, authorization decisions, active/recent tasks and a compact evidence index. The original briefing stays lossless in the Program record; after a Program Definition is persisted, later planning requests carry a reference/hash instead of retransmitting the full briefing. Raw evidence remains authoritative and is never replaced by summaries.

SQLite uses WAL mode, NORMAL synchronous mode, busy timeout, indexes, and an integrity check endpoint. Program and autonomous-run history is database-backed; the open-source distribution contains no bundled program-specific historical records. The Model Router never opens the SQLite file directly; BountyPilot retrieves the required Program context and includes it in controlled model requests.


### Work-package execution

The Master does not hand one physical command at a time to Qwen. A planning response can contain multiple ordered objectives with detailed worker instructions, preferred tool hints, verification criteria, stop conditions and decision points. BountyPilot sends the complete package to local Qwen in one local inference request. Qwen selects an available capability from the infrastructure catalog; BountyPilot mechanically authorizes the target, while the gateway handles execution and infrastructure availability. Model Router is reserved for strategic planning, evidence analysis, finding verification and genuine strategic decision boundaries.

BountyPilot includes a worker capability profile in the Master context so the Master knows what the local Qwen worker is expected to handle. Detailed instructions are generated when precision is required; the worker is not expected to infer mission strategy.

## Worker advisory loop

The Worker may return operational observations and suggestions for the Master after executing a package. BountyPilot persists these as `worker_advisories` and includes them in the next Master context. They are advisory only; the original Program briefing and BountyPilot authorization remain authoritative.

## Hierarchical contextual retrieval — 10.21

BountyPilot 10.21 extends the persistent-memory layer into a retrieval system rather than a simple list of summaries.

```text
RAW EVENTS / RAW EVIDENCE
          |
          +--> Program record
          +--> Run summaries
          +--> Master decisions
          +--> Authorization decisions
          +--> Findings
          +--> Operator instructions
          +--> Tool observations
          |
          v
   MEMORY INDEX + GRAPH
   - SQLite persistence
   - FTS5 lexical candidate retrieval
   - relevance + recency + authority + confidence ranking
   - provenance links to source/evidence IDs
          |
          v
   CONTEXT BUILDER
   - query from current goal/coverage/unresolved/operator hint
   - cross-run Program retrieval
   - bounded context budget
   - no raw evidence substitution
          |
          v
   STATELESS MODEL ROUTER / MASTER
```

Memory is **retrieval**, not model retraining. The Model Router remains stateless for Chat Completions. BountyPilot reconstructs the relevant context from its local database for each Master request.

Memory items are derived views and never become authoritative evidence. Evidence IDs and SHA-256-backed raw artifacts remain the source of truth. A graph link records relationships such as `derived_from` and `supported_by`, so the Master can trace a retrieved memory back to the underlying source/evidence without loading the entire history.

The retrieval layer is deliberately local and deterministic. It does not download another model and does not require an embedding model to be loaded. FTS5 provides candidate retrieval; BountyPilot then ranks candidates using lexical relevance, phrase match, recency, confidence, evidence backing and memory-type authority. This keeps the memory path fast on the existing hardware.

The Program Memory API exposes the bounded retrieval packet, provenance graph and memory statistics for inspection. This is observability only; it does not bypass scope enforcement or give the Master direct database access.


## Stateful-context facade — 10.23

BountyPilot deliberately does not make the Azure Model Router itself stateful. Chat Completions remains stateless. The application behaves statefully by maintaining persistent working, episodic, semantic, procedural and temporal memory, retrieving relevant records, and reconstructing a bounded Master context on every request. Model Router session affinity is used as a best-effort model-selection/prompt-cache continuity hint.

Qwen3-14B is only the operational Worker. No Qwen inference is required for memory creation or retrieval. The memory subsystem uses deterministic structured records, FTS5 and an optional local embedding model; failures fall back to lexical retrieval.


## Final Memory Fabric — 10.29

The final design separates durable application state from model context. The Router and Worker can remain stateless inference endpoints while BountyPilot reconstructs the relevant state on every call.

```text
                    BOUNTYPILOT MEMORY FABRIC
                             |
        +--------------------+--------------------+
        |                    |                    |
   Working State        Program Memory       Raw Evidence
   current package      cross-run history    authoritative
        |                    |                    |
        +----------+---------+                    |
                   v                              |
        FTS5 + semantic embeddings                |
        provenance + temporal metadata             |
        authority + confidence + recency           |
                   |                              |
                   v                              |
          Hybrid Retrieval / Graph                |
                   |                              |
          Context Compiler / budget                |
             +-----+-----------+                   |
             |                 |                   |
          MASTER             WORKER                |
       strategic state     operational state       |
             |                 |                   |
             +-------- Work Package ---------------+
                              |
                         Tool Knowledge RAG
                    43 local operational records
                              |
                        Tool Gateway
                              |
                    target authorization
                              |
                  Kali / Burp / HexStrike
                              |
                              +----> raw evidence
```

Worker memory is persisted as compact episodic observations: cycle, Work Package, execution summary, operational notes, tool summaries, suggestions and decision-required state. Private reasoning is not persisted. Raw tool bodies remain in evidence storage and are authoritative.

Tool Knowledge RAG is independent from mission memory. Its records describe capabilities, syntax, inputs, outputs, workflows, evidence formats and source provenance. It does not grant authorization. The deterministic scope layer answers the target question; tool choice remains available to the intelligent execution pipeline.

Network authorization is host/domain based. A scope entry such as `example.com`, `https://example.com/`, or a path-bearing URL copied from a program brief resolves to the domain/host. All application paths, API routes, query strings and trailing-slash variants under that authorized host are target-equivalent. Subdomains require their own explicit entry or wildcard.

LM Studio supplies the optional semantic embedding service through its OpenAI-compatible `/v1/embeddings` endpoint. BountyPilot caches vectors locally and falls back to FTS5 if the embedding service is unavailable. No separate embedding server is required.


## Memory scope
BountyPilot operational memory is isolated by `program_id`. Master/Worker retrieval cannot cross program boundaries. Reusable tool procedures are maintained separately in Tool Knowledge RAG. Forge conversation history is scoped to the current chat.
