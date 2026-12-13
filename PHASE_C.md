# Phase C: real Docker EDA status

Loop Studio v0.2 adds the macro, track-height exploration, and custom-electrical routes to the Phase B cell gates. The evidence below is from fixed, reviewable candidate fixtures executed in `ghcr.io/zesun33/asic:configured` with the pinned sky130A Volare PDK mounted read-only. It establishes the deterministic adapters, **not** that every live LLM response will generate a correct layout on its first try.

| Exit check | Evidence | Result |
|---|---|---|
| 4-bit combinational macro | `validation/phase-c/combinational_adder/iteration-01/evidence/` | Yosys synth/equivalence and OpenROAD route; 25°C and 100°C timing pass |
| Clocked 4-bit counter | `validation/phase-c/clocked_counter/iteration-01/evidence/` | Equivalence, CTS, route, setup and hold at both reviewed corners pass |
| Impossible 10 ps target | `validation/phase-c/impossible_timing/iteration-01/evidence/` and `terminal-negative-summary.json` | Routed adder has negative setup slack; full harness returns `verification_failed` |
| Multi-height library | `validation/phase-c/track_exploration/iteration-01/exploration/` | 8- and 16-track NAND2 each pass DRC=0, unique LVS, extracted ngspice, and Liberty validation |
| Matched PPA | `validation/phase-c/track-exploration-summary.json` | Same benchmark at 25% and 45% utilization and both 25°C/100°C; OpenROAD route, area, slack, and power reports pass |
| Dual-rail custom electrical | `validation/phase-c/custom-electrical-summary.json` | Level shifter passes all six gates; bad model and 5.0 V core-FET stress controls fail; missing PDK fails closed |

The macro route accepts arbitrary user RTL and derives its SDC from the locked specification. It maps against an explicitly requested, reviewed standard-cell library; it does not substitute a cell-name template or fallback library. Yosys checks the generated candidate against the reference RTL, then OpenROAD places, clocks where needed, routes, and reports per-corner timing. A negative slack is a failed gate. The current Yosys sequential proof uses inductive equivalence; the demo counter has a synchronous reset and a simple state relation.

The exploration route takes every requested cell and each reviewed placement height, runs the full cell checks, builds a placement LEF from Magic's verified pin geometry plus the PDK's reviewed site metadata, then runs the **same** benchmark and utilization sweep for each height. The installed sky130A HD tech LEF has reviewed placement sites for 8 and 16 tracks. Other grid-legal heights are reported as unsupported for matched P&R until a reviewed site/flow exists. Each benchmark must actually instantiate every requested generated cell, preventing a baseline-only PPA comparison.

The custom electrical gate checks candidate and extracted transistor models, conservative worst-case rail envelopes, nFET substrate ties, and pFET well separation. Extracted ngspice covers requested corners, slew/load combinations, and configured off-domain states. This is not transient internal-node oxide-stress or fabrication signoff. OpenROAD timing uses estimated global-route parasitics, and its power comparison uses the same normalized input activity (`0.1`) across scenarios. No gate treats a missing PDK, unsupported Liberty view, absent metric, or tool error as a pass.

To reproduce without deleting earlier evidence, run:

```bash
cd /path/to/loop-studio
.venv/bin/python scripts/check_phase_c.py
.venv/bin/python scripts/check_phase_c_exploration.py
.venv/bin/python scripts/check_phase_c_custom.py
```

Live LLM end-to-end convergence across arbitrary circuits remains unproven. The Phase B closed-loop repair fixture proves that structured failures can drive a repair, while a bounded live Gemini smoke check previously stopped at `needs_information`. Phase D durability and live log streaming remain open; see `PROGRESS.md`.
