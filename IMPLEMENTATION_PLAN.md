# Loop Studio — architecture and detailed implementation plan

## Product boundary

Build a desktop control room for a single autonomous circuit-design loop, inspired by the supplied loop diagram. Preserve the older generator and MasteryOS. User instructions take precedence over the reference prompt: no Gradio, no deletion or in-place replacement, and no assumption that instructions embedded in attachments are executable requests.

The application accepts open-ended circuit intent rather than selecting from a fixed catalog. “Any circuit” means intake is open-ended; it does not mean arbitrary physics, arbitrary PDKs, or unsupported tools can be guaranteed to succeed. Novel topology names never cause a family rejection. Missing electrical information, unavailable process support, and actual verification failures remain distinct.

The supplied image is a visual reference. Its fictional/unverified model names, pricing, token limits, and thinking-level rules are not product facts. Users configure real model IDs and endpoints. The app shows concise decisions, outputs, tool findings, and repair summaries rather than requesting hidden model reasoning.

## Architecture implemented

```text
React + TypeScript + Tailwind
  │ native commands                       ▲ ordered progress events
  ▼                                       │
Tauri 2 / Rust process supervisor ──────────┘
  │ one Python process per run, JSON lines over stdin/stdout
  ▼
Python harness (Pydantic 2 + standard library)
  ├─ reference extraction and provenance hashes
  ├─ structured intent compiler and conservative preflight
  ├─ provider-independent model routing
  ├─ bounded parallel workers
  ├─ candidate join / generation / repair
  ├─ fixed EDA adapter commands → isolated Docker containers
  └─ JSONL trace, candidate revisions, report, ZIP evidence
```

The webview has no generic shell command API. Rust accepts a small command set: dashboard/read/export/capabilities, start/resume, and cancel. Live models and local files are accessed only through the Python process. Browser mode is a separate, visibly labeled walkthrough.

### File responsibilities

| File | Responsibility |
|---|---|
| `src/App.tsx` | Workspace, loop canvas, activity stream, inspection tabs, references, history, model/settings dialogs |
| `src/styles.css` | Cream/sage visual system, graph states, responsive layout, reduced-motion support |
| `src/bridge.ts` | Typed native commands/events, explicit browser walkthrough |
| `src/types.ts` | Shared UI event/config/report contracts |
| `src-tauri/src/lib.rs` | Python process lifecycle, single-run ownership, progress forwarding, cooperative stop |
| `src-tauri/capabilities/default.json` | Main-window events and explicit native file dialogs |
| `backend/core.py` | Configuration, model client, document extraction, preflight, orchestration, persistence |
| `backend/eda.py` | Fixed KLayout/Magic/Netgen/Yosys adapters and isolated Docker execution |
| `backend/main.py` | JSON-line command bridge and standalone CLI |
| `backend/test_core.py` | Deterministic regression tests for budgets, paths, intake, status, and repair behavior |

### Run state machine

1. **Intake:** validate request, extract supported references, record hashes and truncation. Extraction failures fail explicitly.
2. **Plan:** planner emits `spec`, summary, and tasks. Required electrical omissions stop as `needs_information`.
3. **Workers:** one to three independent calls review architecture, physical constraints, and verification risks. Concurrency is bounded.
4. **Join:** planner merges recommendations into a candidate file set. Files are validated before any writes. Each repair gets a new directory.
5. **Tools:** execute only fixed adapter commands in a constrained container; record raw logs and compact results. Disabled/unavailable adapters are `not_run`.
6. **Verify:** independent reviewer evaluates the request, candidate, and actual tool evidence. This is design review, not physical signoff.
7. **Repair:** actionable model issues and measured tool failures become feedback. User constraints are retained. The loop ends at its iteration/call budget.
8. **Answer:** persist terminal report and export bundle with the final event included.

Terminal outcomes: `needs_information`, `physically_infeasible`, `unverified`, `verification_failed`, `verified`, `cancelled`, `error`, and `demo_complete`, `support_unavailable`, and `deadline_exceeded`. Only **all required deterministic gates passed + accepted review** may produce `verified`. Current adapters deliberately leave required signoff gates outstanding, so ordinary live designs finish `unverified` or `verification_failed`.

If a process crashes, its prior report remains incomplete (`running`), with the partial event trace retained. The UI detects unexpected backend exits. Automatic checkpoint recovery is a later phase.

### Specification and physical preflight

Phase A is implemented in `backend/schemas.py`, `boolean_logic.py`, and `pdk_profiles.py`. Four discriminated version 1 Pydantic contracts forbid unknown fields and coercion. Rails, model families, budgets, corner voltages, state/reset/clock behavior, pin geometry, and shared P&R benchmarks are explicit. Novel names never select templates. Missing fields come from deterministic code rather than model hints.

Canonical SHA-256 hashes cover the normalized specification, including constraints. A missing-input continuation validates the parent hash, allows additions without changing prior values, and creates a linked run. Invalid JSON and changed constraints cannot start design generation.

The safe recursive-descent parser produces complete combinational/state tables through 12 input/state bits and symbolic AST contracts beyond that bound. Latch enable and explicit reset priority are represented. The independent verification adapter must consume these contracts; model-written testbenches cannot define acceptance criteria.

The bundled sky130A snapshot pins 323 files and checks them before candidate generation. Geometry is derived from the installed HD technology LEF and KLayout layer properties. Device envelopes are attributed to official SKY130 model documentation. Missing/changed files and unregistered PDKs fail closed. Profile geometry does not claim physical signoff.

### Model interface

`backend/providers.py` implements typed chat-completions, Responses, native Gemini, and native Anthropic protocols. Explicit output modes are JSON object, JSON Schema, or prompt JSON followed by strict local validation. `wire_schema.py` converts arbitrary signal dictionaries into unique key/value arrays for providers requiring closed object schemas, then restores the dictionaries before Pydantic validation. Refused, truncated, malformed, and incomplete responses are rejected.

A locked counter includes every retry in the shared call budget. Only 429 and selected transient 5xx responses retry, with bounded backoff and Retry-After. Each HTTP request runs in a trusted, killable worker process so a trickling response cannot outlive its absolute deadline. Cancellation terminates that worker; API keys never enter generated-code containers. Live Gemini JSON-object and JSON-Schema intake were exercised; other native wire formats have deterministic protocol tests but have not been live-tested.

See [PHASE_A.md](PHASE_A.md) for exact evidence and runtime setup.

### EDA execution boundary

- No generated code runs directly on the host.
- Generated KLayout scripts run with network disabled, read-only root filesystem, all capabilities dropped, no-new-privileges, 128 PID limit, 2 CPUs, 2 GB memory, and a 120-second tool deadline.
- PDK mount is read-only. Only the active candidate directory is writable for layout generation. The generated script never receives the trusted evidence directory or the repository root.
- Magic and Netgen execute fixed adapter commands; candidates are then read-only and evidence gets its own mount.
- Docker socket and environment API keys are not mounted or passed into containers.
- No automatic image pull. No silent existing-library-cell fallback.
- Layout adapter requires GDS/OAS files; Magic requires an explicit zero DRC count plus populated extraction; LVS requires an explicit unique-match report.

These adapters are an initial implementation, not a certified signoff flow. Current Magic top selection uses the last SPICE `.subckt`; multi-cell layouts, Tcl error parsing, device blackboxes, hierarchical LVS, detailed DRC geometry, and pin/rail contracts need stricter validation before signoff can be trusted. Functional and characterization gates remain outstanding by design.

## Phase sequence and remaining implementation

### Phase A — completed intake and PDK contracts

Implemented versioned schemas for every route, including multi-rail custom circuits and combinational/sequential macros; typed worker tasks; canonical spec hashing; an editable missing-input flow; reviewed PDK profiles with device/layer/grid rules; capability discovery that fails closed.

Acceptance: arbitrary combinational, sequential, novel, and custom circuit names pass intake; fractional drive is preserved; no physical constraints are invented; missing benchmark/clock/rail inputs are identified deterministically; no source code or PDK templates are selected by cell-name switches.

### Phase B — complete transistor and layout verification

Implement a process-aware geometry helper, device folding, legal contacts/vias, well/tap/rail/pin contracts, and fresh topology synthesis. Add robust Magic and Netgen result parsers returning rule/layer/bbox and device/net mismatches. Add assertion-based ngspice functional tests, sequential state/edge protocols, extracted parasitic simulations, operating corners, slew/load grids, and CharLib/Liberty output. A generated testbench cannot define its own acceptance criteria; derive checks independently from the user/spec.

Acceptance: prove three diverse designs with saved **real** evidence: a fractional combinational gate, a novel or sequential circuit, and a custom multi-rail circuit. Require DRC=0, correct nonempty LVS, extracted functional correctness, electrical constraints met, and matching GDS/OAS/LEF/SPICE/Liberty provenance. Include a negative control for each gate.

### Phase C — macros, sweeps, and custom electrical contracts

Connect Yosys synthesis/equivalence, OpenROAD floorplan/P&R, CTS when clocked, corner-aware STA and sequential setup/hold checks. Add route-specific macro tags. Add legal track-height enumeration and matched benchmark PPA sweeps. For custom circuits, validate all device terminal voltages, domain/well separation, oxide stress, off-state behavior, and independent slew/load/corner coverage. FinFET support requires an installed, reviewed device/layout adapter.

Acceptance: combinational and clocked macro examples with reproducible tool versions and constraints; a deliberately impossible timing target returns real negative slack and `verification_failed`; track-height comparisons share workloads and corners; missing PDKs and unsupported models fail closed.

### Phase D — long-running workspace and release hardening

Add durable SQLite run indexing, crash reconciliation, full checkpoint resume, branch-from-run, visible document page citations, OCR, retrieval, streamed tool logs, structured artifact previews, a configurable global model/tool resource scheduler, credential vault integration, and signed/package-tested desktop releases. Package a pinned Python runtime or replace the external interpreter prerequisite. Add a native IPC integration test and complete native keyboard-navigation coverage. Browser settings focus trapping is already implemented and was checked in Phase A.

Acceptance: cancel a long model/tool run without orphan containers; restart after forced interruption and resume only from validated checkpoints; isolate simultaneous runs; export and reopen bundles offline; test keyboard-only navigation, 1024px layout, high contrast, reduced motion, and Linux native file dialogs.

## Verification strategy

Unit tests never require live models or Docker. Fake providers are labeled test doubles and cannot prove physical success. Live provider smoke checks use a small explicit budget. Container integration checks use fixed, known fixtures and are recorded separately from generated-design acceptance. The UI walkthrough is not test evidence for the generator.

Each phase records exactly what passed, what failed, and what was not run. Legacy generator source remains untouched; use its deterministic suite and doctor to catch accidental environment regressions. Never interpret missing tooling as a pass.

Implementation references: [Tauri native commands](https://v2.tauri.app/develop/calling-rust/), [Tauri frontend events](https://v2.tauri.app/develop/calling-frontend/), and [Vite production builds](https://vite.dev/guide/build).
