# Phase A — intake, providers, and process contracts

Implemented in the existing Loop Studio directory. Legacy generator and MasteryOS source were not changed. Physical signoff is **not** complete; Phases B–D remain open.

## Implementation

| Area | Files and behavior |
|---|---|
| Route contracts | `backend/schemas.py`: strict, versioned cell/macro/exploration/custom schemas; finite fractional drives; rails/domains; device families; budgets; corners; P&R workloads; state and electrical contracts |
| Boolean/state expectations | `backend/boolean_logic.py`: bounded recursive-descent grammar; no `eval`/`exec`; precedence; explicit reset priority and latch enable; exhaustive tables through 12 bits, symbolic contracts for wider designs |
| Reviewed process support | `backend/pdk_profiles.py`, `backend/profiles/sky130A.json`: validate 323 pinned process files and SPICE dependencies; source-attributed model envelopes; installed LEF site/track data and KLayout layers; fail closed on missing/changed/unreviewed PDKs |
| Model transport | `backend/providers.py`: chat-completions, Responses, native Gemini, native Anthropic; explicit output modes; rejection of truncated/refused responses; retries within shared call budget; killable HTTP worker with absolute deadline |
| Portable structured output | `backend/wire_schema.py`: closed provider schemas with dictionary entry arrays; duplicate keys rejected; original strict Pydantic contract remains authoritative |
| Resume | `backend/core.py`, `backend/main.py`, `src/bridge.ts`, `src/App.tsx`: editable missing-input JSON; canonical parent hash check; preserve existing values; append missing records; new run linked by `parent_run_id`; no second planner reinterpretation |
| Runtime/UI | Local Python virtual environment; native `LOOP_PYTHON` override; provider/mode selectors; deadline/retry controls; installed PDK and image capability inspector |
| Status integrity | Required gate names are independently checked; missing or duplicate evidence cannot produce `verified`; immutable spec hash checked after each iteration |

The deterministic contract accepts ordinary and novel names alike. Device-family capability lists identify available process models; they are not circuit-family or cell-name whitelists. Input arrays may be empty for constant cells and explicit zero-input custom contracts.

## Executed checks

- Loop Studio regression suite: **78 passed**. Includes arbitrary sequential and combinational names, fractional values/labels, multi-rail intake, malicious Boolean input, 5.5-track rejection, 5 V core rejection, missing clock/rail/benchmark fields, changed PDK files, resume immutability, corrupt checkpoints, native protocol payloads, bounded retries, concurrent budgets, hard HTTP timeout/cancellation, and empty gate-set rejection.
- Legacy suite: **291 passed, 8 deselected**; legacy doctor exit **0**; uninstalled `gt2n` negative control exit **3**.
- Frontend TypeScript/production build passed. Rust offline test/build passed; Rust currently has **zero native integration tests**, so this is build evidence only.
- Installed sky130A snapshot `a519523b0d9bc913a6f87a5eed083597ed9e2e93`: **323 file hashes validated**.
- Live native Gemini JSON-object intake: run `f1d9d278adb44e2e`, **1 call**, **7,223 reported tokens**, `needs_information`, fractional drive preserved.
- Live native Gemini JSON-Schema intake after dictionary conversion correction: run `47474173c45346fc`, **1 call**, **7,360 reported tokens**, `needs_information`, fractional drive preserved.
- Browser inspection: provider/mode controls, deadline/retry fields, capability inspector, settings layout, Shift+Tab focus wrap. Full native resume/file-dialog UI automation remains Phase D work.
- Guardrail scan found no Python `eval`/`exec` calls in the scanned implementation; legacy bridge remains Gradio-free and legacy `AGENT_TOOLS` remains read-only.

Artifacts are under `validation/phase-a/`; live run bundles retain specifications, events, model usage, and configuration metadata without API keys. The earlier failed sandbox-network smoke and pre-correction structured smoke remain separate history entries rather than being erased.

## Reproduce

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
# Use a Python environment containing pytest and Pydantic:
../.venv/bin/python -m pytest -q loop-studio/backend/test_core.py --tb=short  # from agentic/
# From loop-studio/:
.venv/bin/python scripts/check_phase_a.py
.venv/bin/python scripts/check_phase_a.py --capabilities
.venv/bin/python scripts/check_phase_a.py --live --structured
npm run build
cargo test --offline --manifest-path src-tauri/Cargo.toml
npm run desktop
```

Live checks consume a single configured-provider request and intentionally stop at missing information. They do not generate or verify physical designs. The optional capability probe uses a named, read-only, network-isolated container with CPU/RAM/PID limits and cleanup.

## Phase B handoff

The configured ASIC image was actually inspected. KLayout, Magic, ngspice, Yosys, OpenROAD, and CharLib commands are available; **`netgen` is absent from PATH**. Capability status is therefore `support_unavailable`. The legacy environment reports a separate installed Netgen image, but Loop Studio does not silently switch images. Add explicit, recorded per-tool image routing or a reviewed image with Netgen before claiming an LVS pass.

Still required: process-aware layout helper; explicit spec top selection; strict Tcl/DRC/LVS parsers; extracted-netlist functional and timing assertions; characterization/Liberty with provenance; three diverse generated designs with real Docker evidence and deliberate-defect controls. Macro P&R/CTS/STA, matched track-height sweeps, device terminal stress checks, SQLite/crash durability, and offline reopen remain later phases. No run has earned complete physical `verified` status in this phase.

## Sources used for provider/profile implementation

- [OpenAI structured output](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=responses): Responses output format and refusal/incomplete handling.
- [Google native GenerationConfig](https://googleapis.github.io/js-genai/release_docs/interfaces/types.GenerationConfig.html): JSON MIME type and response JSON Schema fields.
- [Anthropic structured output](https://platform.claude.com/docs/en/build-with-claude/structured-outputs): Messages output configuration and supported schema subset.
- [SKY130 core NFET model](https://github.com/google/skywater-pdk/blob/main/docs/rules/device-details/nfet_01v8/index.rst), [core PFET](https://github.com/google/skywater-pdk/blob/main/docs/rules/device-details/pfet_01v8/index.rst), [IO NFET](https://github.com/google/skywater-pdk/blob/main/docs/rules/device-details/nfet_g5v0d10v5/index.rst), [IO PFET](https://github.com/google/skywater-pdk/blob/main/docs/rules/device-details/pfet_g5v0d10v5/index.rst): device model validity envelopes. These are conservative model contracts, not foundry fabrication approval.
