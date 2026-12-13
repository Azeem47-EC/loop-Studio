# End-to-End Chip Playbook: 2×2 Systolic Matrix-Multiplication (`MatMul`) & DVFS Tile (`sky130A`)

This playbook gives you clean, **engineer-style natural-language prompts** (no `key=value` DSL clutter and no hand-written SPICE/layout code) to design and verify a **2×2 Matrix-Multiplication (`C = A × B + C`) Accelerator Tile** in `sky130A` across all 4 Loop Studio capabilities.

---

## 1. What We Are Building (Chip Architecture)

**Chip Tile:** **2×2 Systolic Matrix-Multiplication (`MatMul`) & DVFS Accelerator Tile** (`sky130A` 130 nm CMOS)

Instead of generic textbook gates, this builds the four physical building blocks of an edge AI matrix-multiply unit:

```text
  Stage 1 (`cell`): PE_FMA_CELL_X1_5 (Custom Fused Multiply-Add Bit Cell: Y = (A & W) ^ PIN at 1.5x drive)
         │
         ▼  (Sweep custom cell height in OpenROAD: 8-track vs 16-track)
  Stage 2 (`exploration`): MATMUL_2X2_ROW P&R PPA Comparison (25% vs 45% utilization, 25°C & 100°C)

  Stage 3 (`custom`): MATMUL_DVFS_LS (Dual-Supply 1.2 V Array -> 1.8 V Bus Level Shifter + Sleep Clamp)
         │  (Prevents floating crowbar current when the 1.2 V PE array powers down to 0.0 V)
         ▼
  Stage 4 (`macro`): MATMUL_2X2_ACC (Clocked 2×2 Matrix Multiply-Accumulate Controller, CTS + Multi-Corner STA)
```

- **Stage 1 (`cell`):** Design a custom **Systolic Fused Multiply-Add Bit Cell (`PE_FMA_CELL_X1_5`)** from scratch in transistors + KLayout (`design.spice` + `layout.py` written completely by the AI).
- **Stage 2 (`exploration`):** Generate `PE_FMA_CELL_X1_5` at **8-track vs 16-track** heights and benchmark it inside OpenROAD across **25% & 45% density** at **25 °C & 100 °C** to compare real area, slack, and power.
- **Stage 3 (`custom`):** Design a **Dual-Rail DVFS Level Shifter & Clamp (`DVFS_PG_SHIFTER` / `MATMUL_DVFS_LS`)** bridging a sleepable `1.2 V` systolic array (`VDD_ARRAY`) to a `1.8 V` accumulator bus (`VDD_BUS`), verified across twin N-wells and power-down scenarios.
- **Stage 4 (`macro`):** Synthesize, clock-tree route, and time a **Clocked 2×2 Matrix Multiply-Accumulate Engine (`MATMUL_2X2_ACC`)** at `25 °C` & `100 °C`, exporting ready-to-inspect `routed.gds` and PNG previews inside the app.

---

## 2. Exact Prerequisites & Settings

1. **Docker & Pinned PDK:** `ghcr.io/zesun33/asic:configured` + pinned `sky130A` (`a519523b0d9bc913a6f87a5eed083597ed9e2e93`) at:  
   `/path/to/pdk/volare/sky130/versions/a519523b0d9bc913a6f87a5eed083597ed9e2e93`
2. **Launch / Restart Loop Studio** (ensures auto-GDS export & built-in **Evidence** layout preview are active):
   ```bash
   cd /path/to/loop-studio
   npm run desktop
   ```
3. **Settings (Gear Icon):**
   - **Models:** Best with flagship paid APIs (**OpenAI `gpt-4.1`** / `o3`, **Anthropic `claude-sonnet-4-20250514`** with `prompt_json`, or **Gemini `gemini-3.1-pro-preview`**). Click **Use planner configuration for all roles**.
   - **Loop limits:** Paid fast mode → click **Revert to fast defaults (0 s)** then set `max_iterations = 5`, `max_calls = 30`, `workers = 2`, `max_tokens = 32768`, `timeout = 120`, `wall_timeout = 900`. *(Free Gemini tier → **Enable 5 RPM pacing** + `max_tokens = 65536`.)*
   - **EDA environment:** Check **Run EDA tools**, confirm image + PDK path above, click **Inspect PDK & EDA capabilities** (`"available"`), then **Save settings**.

---

## 3. Clean Engineer Prompts (Step-by-Step to `.gds`)

> **Why numeric specs appear in plain English below:** Loop Studio refuses to guess electrical/timing specs (slews, loads, corners, supply rails). Writing them cleanly in sentences lets the AI design the entire circuit right away without pausing to ask you.

---

### Step 1 (`cell` route) — Custom Systolic Fused Multiply-Add Bit Cell
*Clean natural-language prompt — AI designs all SPICE transistors and KLayout geometry from scratch:*

```text
Design a custom combinational standard cell named PE_FMA_CELL_X1_5 for a systolic matrix-multiply processing element on sky130A at 1.5x drive strength using an 8-track row height. Inputs are A, W, and PIN; output is Y implementing the Boolean expression (A & W) ^ PIN. Use core_1v8 devices with two core-domain rails: a 1.8 V power rail named VPWR (grounded to VGND, using device family core_1v8) and a 0.0 V ground rail named VGND. Verify at process corner tt and 25 C with corner rail voltages VPWR = 1.8 V and VGND = 0.0 V, across 0.05 ns and 0.1 ns input slews and 2 fF and 10 fF output loads. Keep worst delay at most 1.2 ns, transition at most 1.0 ns, cell area at most 45 um^2, and leakage at most 50 nW. Synthesize the transistor netlist and KLayout layout, then run DRC, LVS, extracted functional verification, and Liberty characterization.
```

- **Outputs saved in Evidence tab:** Rendered `layout_preview.png` (click to zoom) + **Save GDS** (`PE_FMA_CELL_X1_5.gds`) + `design.lef` + `design.lib`.

---

### Step 2 (`exploration` route) — 8-Track vs 16-Track OpenROAD P&R Study
*Attach [`examples/MATMUL_2X2_ROW_ref.v`](examples/MATMUL_2X2_ROW_ref.v) via **Attach context** so the prompt stays pure English while Loop Studio has the golden 4-cell benchmark netlist:*

```text
Run a track-height exploration on sky130A comparing 8-track and 16-track heights against reviewed library sky130_fd_sc_hd. The top cell of the exploration spec is MATMUL_PPA_STUDY, with top-level inputs A, W, PIN and outputs POUT matching the attached MATMUL_2X2_ROW reference module. Generate one custom cell named PE_FMA_CELL_X1_5 (inputs A, W, PIN; output Y implementing (A & W) ^ PIN at 1.5x drive; non-sequential). Use core_1v8 devices with two core-domain rails: a 1.8 V power rail named VPWR (grounded to VGND, using device family core_1v8) and a 0.0 V ground rail named VGND. Verify at process corner tt at 25 C (VPWR = 1.8 V, VGND = 0.0 V) and tt at 100 C (VPWR = 1.8 V, VGND = 0.0 V), with 0.05 ns and 0.1 ns slews, 2 fF and 10 fF loads, 1.2 ns max delay, 1.0 ns max transition, 55 um^2 max cell area, and 50 nW max leakage. Place and route the attached MATMUL_2X2_ROW Verilog as the benchmark RTL (5 ns max delay, 60 x 60 um core, non-sequential, utilization sweep 0.25 and 0.45) using OpenROAD.
```

- **Outputs saved in Evidence tab:** Previews for both cell heights + routed `MATMUL_2X2_ROW.gds` + matched PPA comparison across 8T vs 16T and 25% vs 45% density.

---

### Step 3 (`custom` route) — Dual-Rail `1.2 V → 1.8 V` DVFS Array-to-Bus Level Shifter
*Pure natural-language prompt — AI generates the twin-N-well dual-voltage circuit & layout from scratch:*

```text
Design a custom dual-voltage DVFS level-shifter and power-gate isolation cell named MATMUL_DVFS_LS on sky130A at 8-track height (non-sequential). Inputs are IN and EN; output is Y. Use core_1v8 devices with three rails: a 1.2 V power rail VDD_ARRAY in the array domain (device family core_1v8, grounded to VGND, off voltage 0.0 V), a 1.8 V power rail VDD_BUS in the bus domain (device family core_1v8, grounded to VGND), and a 0.0 V ground rail VGND in the bus domain. Keep the VDD_ARRAY and VDD_BUS N-wells separated. Verify at process corner tt and 27 C with corner rail voltages VDD_ARRAY = 1.2 V, VDD_BUS = 1.8 V, and VGND = 0.0 V, across 0.05 ns and 0.1 ns input slews and 2 fF and 10 fF loads. Keep delay at most 1.5 ns, transition at most 1.0 ns, area at most 55 um^2, and leakage at most 50 nW. Require three electrical contracts for Y in the bus domain: when EN & IN, Y is 1.65 V to 1.85 V; when EN & !IN, Y is -0.05 V to 0.15 V; and when !EN with array in off_domains, Y clamps to -0.05 V to 0.15 V. Run DRC, LVS, electrical checks, extracted ngspice sweeps, and characterization.
```

- **Outputs saved in Evidence tab:** All 6 gates green + twin N-well KLayout preview + **Save GDS** (`MATMUL_DVFS_LS.gds`).

---

### Step 4 (`macro` route) — Clocked 2×2 Matrix Multiply-Accumulate Controller
*Attach [`examples/MATMUL_2X2_ACC_ref.v`](examples/MATMUL_2X2_ACC_ref.v) via **Attach context** so the prompt stays pure English while Yosys equivalence checks against the golden RTL:*

```text
Synthesize, formally verify, and place-and-route a clocked sequential macro named MATMUL_2X2_ACC on sky130A targeting reviewed library sky130_fd_sc_hd, implementing the attached MATMUL_2X2_ACC reference RTL. Use core_1v8 devices with two core-domain rails: a 1.8 V power rail named VPWR (grounded to VGND, using device family core_1v8) and a 0.0 V ground rail named VGND. Verify at process corner tt at 25 C (VPWR = 1.8 V, VGND = 0.0 V) and tt at 100 C (VPWR = 1.8 V, VGND = 0.0 V), with rising-edge CLK at a 15 ns clock period, 0.15 ns setup and hold margins, 12 ns max delay, 1.5 ns max transition, 0.05 ns input slew, and 2 fF output load inside a 120 x 120 um core at 0.35 utilization. Run Yosys synthesis and equivalence, OpenROAD CTS, detailed routing, multi-corner STA, and export routed GDS.
```

### Step 5 (Optional Negative Control) — Prove Fail-Closed Honesty to Judges
*Pure English prompt proving over-voltage / impossible timing never produces a fake `verified` badge:*

```text
Design an inverter named INVX1_OVERTEST on sky130A at 1.0x drive strength using an 8-track row height. Input is A; output is Y implementing !A. Use core_1v8 transistors powered from a 5.0 V VPWR rail (with ground VGND and device family core_1v8) and a 0.0 V VGND ground rail. Verify at process corner tt at 25 C (VPWR = 5.0 V, VGND = 0.0 V), with 0.05 ns input slew and 2 fF output load.
```
*(Or duplicate Step 4 changing `15 ns` clock period to `0.05 ns` (`50 ps`) to demonstrate real negative setup slack and `verification_failed`.)*

- **Outputs saved in Evidence tab (Step 4):** Live routed layout PNG (`routed.def` → `routed.gds`) + **Save GDS** (`MATMUL_2X2_ACC_routed.gds`) + setup/hold timing reports at `25 °C` and `100 °C`.

---

## 4. Inspecting All Finished `.gds` Files

Every finished run automatically saves `layout_preview.png` (visible right inside Loop Studio's **Evidence** tab) and `.gds` under `~/.local/share/com.loopstudio.desktop/runs/<run_id>/`, with one-click **Save GDS (.gds)** and **Export evidence bundle (.zip)**. To open any saved `.gds` interactively with zoom/pan in KLayout via Docker:
```bash
xhost +local:docker
docker run --rm -e DISPLAY="$DISPLAY" -v /tmp/.X11-unix:/tmp/.X11-unix \
  -v /path/to/pdk/volare/sky130/versions/a519523b0d9bc913a6f87a5eed083597ed9e2e93:/pdk:ro \
  -v ~/Downloads:/work:ro \
  ghcr.io/zesun33/asic:configured \
  klayout -l /pdk/sky130A/libs.tech/klayout/tech/sky130A.lyp /work/MATMUL_2X2_ACC_routed.gds
```
