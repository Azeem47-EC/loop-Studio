# Five Loop Studio judge prompts

These are copy-paste inputs for the **Tauri desktop app**, in recommended presentation order. Select the same model for planner, worker, and reviewer if only one paid API is available. Enable **Run EDA tools** and check the installed sky130A capability profile first. A live model run earns `verified` only after the Docker gates pass; a model can require a bounded repair or return `needs_information`/`verification_failed`. The fixed-fixture evidence for these routes is in [PHASE_C.md](PHASE_C.md).

## 1. Combinational macro: 4-bit adder

```text
Create a synthesized 4-bit ripple-carry adder macro in sky130A. The top module is RIPPLE4. Inputs A and B are 4-bit buses; output Y is a 5-bit bus. Treat this RTL as the independent, immutable reference:
module RIPPLE4(input [3:0] A, B, output [4:0] Y); assign Y = A + B; endmodule
Generate an equivalent candidate design.v with the same top module. Use only the explicitly reviewed sky130_fd_sc_hd standard-cell library. Core power VPWR is 1.8 V; ground VGND is 0 V; device family is core_1v8. Check TT at 25 C and TT at 100 C, both at 1.8 V. Maximum A/B-to-Y delay is 5 ns. Input slew is 0.05 ns, output load is 2 fF, core is 80 x 80 um, and placement utilization is 35%. Run Yosys synthesis and equivalence, then OpenROAD placement, routing, and per-corner STA in Docker. Export the routed macro artifacts and measured area, timing, and power; report verified only if every required gate passes.
```

## 2. Clocked macro: 4-bit counter

```text
Create a synthesized 4-bit synchronous up-counter macro in sky130A. Top module COUNT4 has inputs CLK and RESET and output Q[3:0]. RESET is active high and sampled on the rising CLK edge. Treat this RTL as the independent, immutable reference:
module COUNT4(input CLK, RESET, output reg [3:0] Q); always @(posedge CLK) if (RESET) Q <= 4'b0000; else Q <= Q + 4'd1; endmodule
Generate an equivalent candidate design.v. Use the explicitly reviewed sky130_fd_sc_hd library. Core power VPWR is 1.8 V; ground VGND is 0 V; device family is core_1v8. Check TT at 25 C and TT at 100 C, both at 1.8 V. Clock period is 10 ns on the rising edge; require 0.1 ns setup and 0.1 ns hold. Input slew is 0.05 ns, output load is 2 fF, core is 80 x 80 um, and placement utilization is 35%. Run Yosys equivalence, OpenROAD CTS and routing, and per-corner setup/hold STA in Docker. Export the synthesized macro and show the clocked evidence; do not mark verified if equivalence, route, setup, or hold fails.
```

## 3. Fractional-drive transistor cell: NAND2

```text
Design a transistor-level NAND2_X3_2 standard cell with arbitrary 3.2x drive strength in sky130A. Inputs are A and B; output is Y; VPWR is the 1.8 V core power rail and VGND is the 0 V ground rail. Device family is core_1v8. The exact Boolean contract is Y = !(A & B). Use an 8-track HD cell height. Check TT at 27 C and 1.8 V with input slews of 0.05 and 0.10 ns and output loads of 2 and 10 fF. Require worst extracted delay at most 1 ns and worst transition at most 1 ns. Generate design.spice and a KLayout layout.py using the reviewed PDK helper. Run Docker KLayout, Magic DRC and extraction, unique Netgen LVS, independent extracted-netlist ngspice truth-table checks, and Liberty characterization. Export GDS, OAS, LEF, extracted SPICE, and validated Liberty. If a gate fails, use its structured failure to repair within the iteration budget without weakening these requirements.
```

## 4. Track-height comparison: matched NAND2 library

```text
Explore two legal sky130A HD placement heights, 8 tracks and 16 tracks, for the same NAND2_X3_2 cell. The cell has inputs A and B, output Y, exact function Y = !(A & B), 3.2x drive strength, VPWR = 1.8 V, VGND = 0 V, and core_1v8 devices. Generate and verify a separate cell at each height. Check TT at 25 C and TT at 100 C, both at 1.8 V, with input slews 0.05 and 0.10 ns and output loads 2 and 10 fF; cell maximum delay and transition are each 5 ns. Use the explicitly reviewed sky130_fd_sc_hd library and this same independent benchmark for both heights:
module BENCH(input A, B, output Y); NAND2_X3_2 u_cell(.A(A), .B(B), .Y(Y)); endmodule
BENCH is combinational, with a 5 ns A/B-to-Y timing target, an 80 x 80 um core, and a matched OpenROAD utilization sweep of 25% and 45%. The benchmark must actually instantiate the generated cell in both runs. For each height, require DRC=0, unique LVS, extracted functional checks, and valid Liberty/LEF before matched placement and routing. Report measured cell area, critical-path slack, routed power, and any routing failure side by side. Do not substitute a stock cell or an unreviewed placement site.
```

## 5. Dual-rail custom transistor circuit: level shifter

```text
Create a custom transistor-level LVLSHFT_L2H level shifter in sky130A. Input A is driven by the low domain at 0/1.2 V; output Y must reproduce A in the high domain at 0/1.8 V. Use low-domain power VDDL = 1.2 V, high-domain power VDDH = 1.8 V, common ground VGND = 0 V, and core_1v8 devices only. Use an 8-track height. For A=1, independently require Y between 1.65 and 1.85 V; for A=0, require Y between -0.05 and 0.15 V. Check TT at 27 C with input slews 0.05 and 0.10 ns and output loads 2 and 10 fF. Generate design.spice and a PDK-helper KLayout layout.py; run Docker layout, Magic DRC/extraction, unique Netgen LVS, conservative device/rail/well stress checks, and independent extracted-netlist ngspice sweeps. Export GDS, OAS, LEF, extracted SPICE, and Liberty if all applicable gates pass. Keep low and high rail domains explicit and never claim transient internal-node oxide-stress signoff.
```

For a quick failure demonstration after the successful adder, duplicate prompt 1 and change **only** its 5 ns timing target to **0.01 ns**. The saved deterministic fixture reports negative slack and `verification_failed`; a live candidate must be measured independently.
