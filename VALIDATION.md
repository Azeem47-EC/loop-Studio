# Validation — 2026-12-06

This records checks actually executed. No universally verified generated circuit is claimed.

| Check | Observed result |
|---|---|
| New backend suite | `37 passed, 17 warnings in 0.54s` |
| Existing generator suite, `SCA_DISABLE_LLM=1` | `291 passed, 8 deselected, 17 warnings in 10.36s` |
| Frontend production build | TypeScript passed; Vite `2205 modules transformed`, built in `776ms` |
| Rust check | `cargo check --offline -q`: exit 0 |
| Native compilation | Debug executable built; final build finished in `8.38s` |
| Debian packaging | `Loop Studio_0.1.0_amd64.deb`, 5.56 MiB, AMD64, debug build |
| Package contents | Executable, desktop entry, icons, and Python backend present; Python/Poppler/WebKitGTK/GTK dependencies declared |
| Native launch | Built executable launched successfully and remained running; native dialog/export interactions were not automated |
| Existing CLI doctor | Exit 0 with Docker access; ASIC/Netgen/CharLib images and SKY130 assets available |
| Uninstalled PDK negative check | `main.py generate mux2 --pdk gt2n --mode deterministic`: exit **3**, PDK unavailable |
| Guardrail scan | No Python `eval`/`exec` calls in scanned legacy directories or the new backend; no Gradio in new application source |
| Live provider intake | Configured Gemini endpoint returned structured C-element intent; preserved `drive_strength: 2.5`; missing VDD produced `needs_information`; 594 reported tokens |
| Real Docker Yosys smoke | Fixed NAND RTL fixture: `rtl_synthesis=passed`; equivalence/P&R/timing all `not_run` |
| Browser walkthrough | Stage updates, completion/history, stop → `cancelled`, settings tabs, and layout visually inspected |
| PDF extraction | A real generated text-PDF fixture was extracted with Poppler in the backend suite |
| JSON-line subprocess stop | Python child received `cancel`, persisted `cancelled`, and wrote an evidence ZIP in the backend suite |

The warnings come from the existing environment's LangSmith/Python deprecation path. Initial sandboxed doctor/Docker/network attempts correctly could not access those services; checks were rerun with the required access. No missing service was recorded as a pass.

## Evidence files

- [Live intake report](validation/live-intake-report.json)
- [Live intake event trace](validation/live-intake-events.jsonl)
- [Yosys check results](validation/yosys-smoke-results.json)
- [Raw Yosys Docker log](validation/yosys-smoke.log)

The Yosys input was a fixed test fixture, not an LLM-generated design. The provider smoke test intentionally stopped at missing information. KLayout/Magic/Netgen adapters were implemented but have **not** been proven end-to-end on generated cells in this build. Functional/electrical characterization, Liberty export, equivalence, OpenROAD P&R/CTS/STA, track-height sweeps, and multi-rail/oxide checks remain outstanding.

The package was built and inspected, not installed system-wide. The native development app was launched; the packaged installation path and native file dialogs still require release acceptance testing. The package is a development/debug build, not a signed production release.

## Phase A — 2026-12-06

78 Loop Studio tests passed; 291 legacy tests passed, 8 deselected. Frontend production build and Rust offline build passed. Installed profile hashes and native Gemini JSON-object/JSON-Schema intake were exercised. See [PHASE_A.md](PHASE_A.md) and `validation/phase-a/` for exact checks, outputs, and limitations. The configured ASIC image lacks a `netgen` executable on PATH; this is reported as unavailable, not passed. No full physical verification claim is made. The older packaged Debian file predates these changes.

---

## Phase B Validation (2026-12-06, Verified After Final Code Edits)

- **Pytest unit & mocked repair suite:** `<venv>/bin/python -m pytest -q backend/test_core.py --tb=short` -> **83 passed** (1.73s).
- **Frontend production build:** `npm run build` (`tsc -b && vite build`) -> **Passed** (built in 568ms).
- **Rust / Tauri test binary:** `cargo test --offline --manifest-path src-tauri/Cargo.toml` -> **Compiled & passed** (0 Rust unit tests defined, exit 0).
- **Real Docker Phase B Exit Gate:** `.venv/bin/python scripts/check_phase_b.py` against `ghcr.io/zesun33/asic:configured` (`sha256:ab776c747b3a2f2e37d0a5d41bbdfa0733b1084621d23b0b48b578ad2f06ef6c`) + RO reviewed Volare sky130A snapshot `a519523b0d9bc913a6f87a5eed083597ed9e2e93` (confirmed in all ten saved Phase B profile files):
  - `design1_nand2_3p2x`: layout, DRC (0), LEF (2.76×2.72 um), LVS unique match (4 devices, 6 nets), functional (4/4), Liberty + Yosys + provenance -> **all passed**.
  - `design2_maj3_1p5x`: layout, DRC (0), LEF (9.2×2.72 um), LVS unique match (12 devices, 11 nets), functional (8/8), Liberty + Yosys + provenance -> **all passed**.
  - `design3_dlatchr_1x`: layout, DRC (0), LEF (23.92×2.72 um), LVS unique match (16 devices, 13 nets), functional (5/5), Liberty + Yosys + provenance -> **all passed**.
  - `design4_lvlshft_l2h`: layout, DRC (0), LEF (10.58×2.72 um), LVS unique match (6 devices, 7 nets), functional (2/2), Liberty + Yosys + provenance -> **all passed**.
  - `closed-loop-repair`: iter 1 DRC fail -> structured feedback -> iter 2 DRC=0 + LVS + functional + characterization -> `status="verified"`, `verified=True`, `iterations=2`.
  - Negative controls: `neg_layout_fail` (`layout: failed`), `neg_drc_fail` (`drc: failed`), `neg_lvs_pin_swap` (`lvs: failed`), `neg_functional_mismatch` (`functional: failed`), `neg_timing_budget_fail` (`characterization: failed`) -> **all caught their deliberate defects**.
  - Summary & artifacts saved under `validation/phase-b/phase-b-summary.json`.

---

## Phase C Validation (2026-12-07)

The earlier sections are historical snapshots. Current Loop Studio version is 0.2.0; this section records the final Phase C code and fixture checks.

| Check | Observed result |
|---|---|
| Legacy + Loop Studio unit suite, `SCA_DISABLE_LLM=1` | **291 passed, 8 deselected, 17 warnings** in 9.84s |
| Docker integration suite | **8 passed, 291 deselected** in 142.18s |
| Macro probe, `scripts/check_phase_c.py` | 4-bit adder and clocked counter passed Yosys equivalence, OpenROAD route, and two-corner timing; deliberate 10 ps target had negative setup slack and full harness returned `verification_failed` |
| Exploration probe, `scripts/check_phase_c_exploration.py` | 8/16-track NAND2 passed layout, DRC, LVS, functional, Liberty, then matched 25%/45% utilization OpenROAD PPA at 25°C/100°C |
| Custom probe, `scripts/check_phase_c_custom.py` | Dual-rail level shifter passed layout/DRC/LVS/electrical/functional/characterization; bad model, over-voltage, and missing PDK controls failed closed |
| CLI environment and missing PDK | `main.py doctor` exited 0; `main.py generate mux2 --pdk gt2n --mode deterministic` exited 3 |
| Guardrail scan | No `eval`/`exec` in scanned Python sources, no Gradio in the GUI bridge, and no acceptance/reporting agent tools |
| UI | TypeScript/Vite production build passed; browser walkthrough visually checked example cards and editor insertion |
| Linux release package | `CARGO_NET_OFFLINE=true npm run tauri -- build` passed; v0.2.0 AMD64 `.deb` built at 3.56 MiB; bundled Phase C backend file sizes matched source after final build |

Saved real Docker evidence is under [`validation/phase-c/`](validation/phase-c/) and summarized in [`PHASE_C.md`](PHASE_C.md). These are fixed, reviewable candidates, not a claim that arbitrary live model output always converges. Transient internal-node oxide stress, fabricated-chip signoff, packaged-runtime portability, and Phase D durability/UI release checks remain open.
