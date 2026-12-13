# Phase B Status & Codex Handoff Report

**Date:** 2026-12-06  
**Workspace:** `/path/to/loop-studio`  
**Phase B Status:** **DONE (Verified with real Docker EDA evidence)**

---

## 1. Delivered Modules & Edits

| Component | Role / Changes |
|---|---|
| `backend/layout_helper.py` | PDK-aware KLayout (`pya`) & host dry-run helper library: `load_pdk_profile`, `snap_nm` (5 nm grid), `um_to_nm`, `legal_track_heights`, `track_height_nm`, `fold_transistor`, `score_spatial_constraints`, and `CellLayout` (`add_tap_column`, `add_power_rails`, `add_nwell`, `place_mos_group`, `add_diff_contact`, `add_poly_contact`, `add_mcon`, `add_via1` with 340×340 pads, `route`, `add_li1_pin`, `add_met1_pin`, `finalize_boundaries`, `export` writing `design.gds` + `design.oas`). |
| `backend/eda_parsers.py` | Strict output parsers: `parse_spice_subckts` (handles `+` continuations & explicit `top_cell` selection), `parse_magic_drc` (detects Tcl errors even on exit 0 and extracts `LOOP_DRC_COUNT`, `DRC_WHY`, `DRC_BOX`), `parse_lef` (`MACRO`, `SIZE`, `PIN` validation), and `parse_netgen_lvs` (parses stdout & `lvs-result.log`, rejects any `**Mismatch**`, pin swap, net mismatch, or property error). |
| `backend/spice_verify.py` | Spec-driven ngspice & signoff generator: `build_functional_testbench` / `parse_functional_log` (combinational truth tables, sequential `edge`/`latch`/`asynchronous` state traces, and `custom` multi-rail `electrical_contracts` + `off_domains`), `build_characterization_testbench` / `parse_characterization_log` (single-invocation sweep + AC input capacitance), `build_liberty_text`, and `validate_provenance` (cross-artifact SHA-256, schema, LEF area, and pin parity). |
| `backend/eda.py` | Isolated Docker runner (`ghcr.io/zesun33/asic:configured`): resolves bind mounts via `.resolve()`, sets `PDK_ROOT=/pdk`, `PDK=<pdk>`, mounts `layout_helper.py` & `pdk_profile.json` read-only with `PYTHONPATH=/opt/loop` when `write_candidate=True`, executes 5 gates for `cell`/`custom`: `layout` -> `drc` (`design.lef` + `extracted_lvs.spice` + `extracted_pex.spice`) -> `lvs` (`/usr/lib/netgen/bin/netgen`) -> `functional` (multi-corner ngspice on `extracted_pex.spice`) -> `characterization` (`design.lib` + `yosys -p "read_liberty -lib /evidence/design.lib"` + `provenance.json`). |
| `backend/pdk_profiles.py` | Fixed `discover_tools()` to include `/usr/lib/netgen/bin` on `PATH` (all 7 tools report `available`) and updated `validate_intake()` so power domains can share a common `ground` rail (`kind == "ground"`). |
| `backend/core.py` | Injects deterministic `expectations` and `layout_helper` API contract into planner/worker context, passes `expectations` into `run_gates()`, and forwards compact `structured` failure JSON into repair feedback. |
| `scripts/check_phase_b.py` | Reproducible real-Docker Phase B exit-gate harness running 4 diverse designs, 1 closed-loop autonomous repair run, and 5 deliberate-defect negative controls into `validation/phase-b/`. |
| `backend/test_core.py` | Expanded with 5 Phase B unit tests (83 tests total). |
| `src/App.tsx` | Updated `guide-note` copy to reflect Phase B EDA adapters (`layout`, `drc`, `lvs`, `functional`, `characterization`, Liberty + provenance) and remaining Phase C integrations. |

---

## 2. Key Technical Findings & Container Behavior

- **Docker container (`ghcr.io/zesun33/asic:configured`, `sha256:ab776c747b3a2f2e37d0a5d41bbdfa0733b1084621d23b0b48b578ad2f06ef6c`):**
  - `netgen` resides at `/usr/lib/netgen/bin/netgen` (not on default `PATH`).
  - `sky130A.magicrc` requires `-e PDK_ROOT=/pdk -e PDK=sky130A`; otherwise it falls back to missing `/usr/local/pdk/...`.
  - Pre-installed `charlib` fails under `ngspice-42` (`Unsupported Ngspice version 42`) and is restricted by `functions.yml`, so Loop Studio uses direct extracted-PEX `ngspice -b` sweeps + `build_liberty_text()` + `yosys` `read_liberty -lib` check.
  - Relative `work` paths passed to Docker bind mounts failed until `backend/eda.py` resolved host paths via `.resolve()`.
- **sky130A geometry rules handled in `layout_helper.py`:** `via1` 340×340 nm pads (`260 nm + 2×30 nm`), `nw_y0 = cell_h_nm // 2 - 120` (`diff/tap.8`), `DIFF_CONTACT_EXT_NM = 475`, `POLY_CONTACT_SPACE_NM = 340`.
- **Netgen LVS strictness:** Netgen prints `"Circuits match uniquely."` even when symmetric input pins (`A`/`B`) are swapped while emitting `**Mismatch**` in pin/summary tables. `parse_netgen_lvs` explicitly fails on any `**Mismatch**` line.

---

## 3. Verification Results (All Run After Final Code Edits)

### A. Unit Tests, Frontend Build, & Tauri Tests
- `<venv>/bin/python -m pytest -q backend/test_core.py --tb=short` -> **83 passed** (1.73s).
- `npm run build` (`tsc -b && vite build`) -> **Passed** (built in 568ms).
- `cargo test --offline --manifest-path src-tauri/Cargo.toml` -> **Compiled & passed** (0 Rust unit tests defined, exit 0).

### B. Real Docker Phase B Exit Gate (`.venv/bin/python scripts/check_phase_b.py`)
All checks passed (`Command exited with code 0`, summary saved to `validation/phase-b/phase-b-summary.json`):

1. **`design1_nand2_3p2x` (fractional 3.2× combinational NAND2):**
   - `layout`: passed | `drc`: DRC=0, LEF 2.76×2.72 um, 4 devices | `lvs`: unique match (4 devices, 6 nets)
   - `functional`: 4/4 checks passed, leakage 0.0033 nW | `characterization`: delay 0.1024 ns, slew 0.10418 ns, dyn power 7.20356 uW, Liberty Yosys read passed, provenance OK.
2. **`design2_maj3_1p5x` (novel non-PDK 1.5× 3-input Majority gate):**
   - `layout`: passed | `drc`: DRC=0, LEF 9.2×2.72 um, 12 devices | `lvs`: unique match (12 devices, 11 nets)
   - `functional`: 8/8 checks passed, leakage 0.7037 nW | `characterization`: delay 0.24998 ns, slew 0.09522 ns, dyn power 11.46179 uW, Liberty Yosys read passed, provenance OK.
3. **`design3_dlatchr_1x` (sequential resettable D-latch):**
   - `layout`: passed | `drc`: DRC=0, LEF 23.92×2.72 um, 16 devices | `lvs`: unique match (16 devices, 13 nets)
   - `functional`: 5/5 checks passed, leakage 1.4132 nW | `characterization`: delay 0.21272 ns, slew 0.09541 ns, dyn power 50.70704 uW, Liberty Yosys read passed, provenance OK.
4. **`design4_lvlshft_l2h` (custom dual-rail 1.2V -> 1.8V level shifter, twin n-well):**
   - `layout`: passed | `drc`: DRC=0, LEF 10.58×2.72 um, 6 devices | `lvs`: unique match (6 devices, 7 nets)
   - `functional`: 2/2 checks passed, leakage 0.0015 nW | `characterization`: delay 0.42634 ns, slew 0.37982 ns, dyn power 1.36675 uW, Liberty Yosys read passed, provenance OK.
5. **Closed-loop autonomous repair (`closed-loop-repair`):**
   - Iteration 1 submitted a layout with a deliberate 50 nm `met1` width defect -> `drc` failed and returned structured DRC JSON.
   - Iteration 2 patched `layout.py` from structured feedback -> all 5 gates passed -> terminal status **`verified`** (`verified: true`, 2 iterations, run ID `6edcd465f3da4cf9`).
6. **Negative Controls (every gate caught its deliberate defect):**
   - `neg_layout_fail` -> `layout: failed` (`drc`..`characterization` blocked `not_run`)
   - `neg_drc_fail` -> `drc: failed`
   - `neg_lvs_pin_swap` -> `lvs: failed` (swapped `A`/`B` caught even when Netgen matched topology)
   - `neg_functional_mismatch` -> `functional: failed` (NOR2 netlist/layout tested against NAND2 spec)
   - `neg_timing_budget_fail` -> `characterization: failed` (5 ps delay/transition budget exceeded)

### C. Live LLM Notes (Bounded Smoke Check)
- Tested `Harness.run()` against live `gemini` (`gemini-3.5-flash-lite` via `../.env`):
  - Before fixing relative mount resolution in `backend/eda.py`, an initial run exposed and drove the `.resolve()` fix in `backend/eda.py`.
  - A short follow-up prompt produced `"device_family": "core"` instead of `"core_1v8"` in planner output, which `validate_intake()` rejected as `needs_information`. Full autonomous live LLM end-to-end cell synthesis remains an area to tune in planner prompts/models rather than part of the deterministic exit-gate assertion.

---

## 4. Remaining Work (Phases C & D) for Codex Continuation

1. **Phase C — Macros, Track-Height Sweeps, & Custom Electrical Contracts:**
   - Wire `macro` route in `backend/eda.py`: Yosys synthesis + equivalence check -> OpenROAD floorplan/placement/CTS (when clocked)/routing/corner-aware STA (explicitly tagged as synthesized macros), plus impossible-timing negative control (`10 ps` adder -> real negative slack -> `verification_failed`).
   - Wire `exploration` route: legal PDK track-height enumeration from reviewed PDK profiles, multi-height library generation & characterization, and matched OpenROAD P&R PPA sweeps.
   - Strengthen `custom` electrical contracts (terminal voltage / oxide-stress bounds across subckt nodes, domain/well separation, slew/load/corner sweeps) and ensure missing PDKs/models fail closed.
2. **Phase D — Workspace Durability & Release Hardening:**
   - SQLite run indexing, crash reconciliation on restart, validated checkpoint resume, and branch-from-run.
   - Live tool log streaming, repair-iteration diffs, structured `.lib`/`.lef`/DRC/LVS/PPA previews, document page citations in UI, clean orphan-container cancellation, native Tauri IPC integration test, dialog focus trapping / keyboard nav, and offline bundle export/reopen verification.
