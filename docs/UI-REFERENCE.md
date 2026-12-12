# BountyPilot UI Reference — Approved Watchfloor

This document is the implementation reference for the approved BountyPilot Watchfloor visual. It is deliberately concrete so future UI work does not drift into a different dashboard design.

## Fixed composition

At the reference desktop viewport (approximately 1536×1024):

```text
┌─────────────────────────────────────────────────────────────────────────────┐
│ BountyPilot │ Programs / Program / Mission │ Search │ controls │ Operator   │
├───────────────┬─────────────────────────────────────────────────────────────┤
│ PROGRAM       │ Mission header │ Model Router │ Qwen │ Kali │ Burp │ Hex   │
│ Overview      │                │ MASTER       │WORKER│EXEC  │ MCP  │Strike│
│ Scope         ├─────────────────────────────────────────────────────────────┤
│ Missions      │ Watchfloor │ Execution │ Tasks │ Evidence │ Findings ...   │
│               ├─────────────────────────────────────────────────────────────┤
│ CURRENT       │ Progress │ Current Work Package │ Attention │ Recent Events │
│ MISSION       ├─────────────────────────────────────────────────────────────┤
│ Watchfloor    │ Work Packages │             LIVE TERMINAL          │Inspector│
│ Execution     │                │                                     │        │
│ Work Packages │                │                                     │        │
│ Decisions     ├─────────────────────────────────────────────────────────────┤
│ Evidence      │ Evidence │ Findings │ Verification / Assurance │ Chat      │
│ Findings      │          │          │                           │           │
│ Verification  │          │          │                           │           │
│ Reports       │          │          │                           │           │
│ Chat          │          │          │                           │           │
│               │          │          │                           │           │
│ PLATFORM      │          │          │                           │           │
│ Models/tools  │          │          │                           │           │
│ Appearance    │          │          │                           │           │
│               │          │          │                           │           │
│ Kali VM       │          │          │                           │           │
└───────────────┴─────────────────────────────────────────────────────────────┘
```

## Geometry

- Global header: ~62px.
- Sidebar: ~232px.
- Main content gutter: 9–12px.
- Mission bar: ~118px.
- Mission tabs: ~42px.
- Summary row: ~188px.
- Execution workspace: at least ~350px.
- Supporting row: ~190px.
- Summary proportions: 21% / 36% / 21% / 22%.
- Execution proportions: 22% / 56% / 22%.
- Panel radius: ~7px.
- The desktop Watchfloor is width-bounded so zoom-out does not create an oversized empty grid.

## Information hierarchy

1. Current Mission and state.
2. Provider/runtime identity.
3. Current Work Package.
4. Operator attention.
5. Recent events.
6. Live execution and terminal.
7. Evidence / Findings / Verification / Chat.

## Terminology

- **BountyPilot** — authoritative control plane.
- **Program** — engagement and isolation boundary.
- **Mission** — durable assessment run.
- **Work Package** — bounded MASTER→WORKER assignment.
- **Task** — durable work unit inside the Mission/Work Package lifecycle.
- **Attempt** — execution/recovery unit.
- **Artifact / Evidence** — captured execution output and source records.
- **Observation** — interpreted record tied to evidence.
- **Assertion** — claim/hypothesis tied to source records.
- **Finding** — reportable security result.
- **Verification / Assurance** — explicit evidence-backed verification state.
- **Model Router** — MASTER inference provider.
- **Qwen3-14B** — WORKER inference provider.
- **Kali Linux** — canonical executor/runtime.

## Appearance

Two base palettes use the same geometry, with Glass as an optional layer:

### Dark Operational

Near-black/navy surfaces, blue active states, restrained green success, amber attention and red STOP.

### White Operational

White/light-blue surfaces, dark readable text, blue active states and the same semantic status palette.

### Glass layer

Translucent panels, controlled blur, subtle cyan/blue/purple depth, readable terminal surfaces and restrained glow. Glass is not a different layout.

## Branding

- `web/bountypilot-logo.png` — dark/glass wordmark.
- `web/bountypilot-logo-light.png` — light-theme wordmark.
- `web/bountypilot-mark.png` — compact/favicon mark.
- Provider cards use fixed optical icon boxes and role labels.

The UI must never imply a live provider connection merely by displaying an identity mark.

## Runtime rule

BountyPilot is Kali-only as a runtime. A Windows host may provide LM Studio/Qwen to the Kali VM; Windows is not a BountyPilot deployment target.

## Execution rule

`terminal.exec` remains arbitrary within the authorized isolated Kali environment. There is no static command/tool allowlist. Authorization is target/action/scope based; genuinely ambiguous authority is surfaced to the operator.
