export const demoPrompts = [
  {
    title: '4-bit ripple adder',
    badge: 'MACRO · COMBINATIONAL',
    summary: 'Yosys equivalence → routed OpenROAD timing',
    prompt: `Create a synthesized 4-bit ripple-carry adder macro in sky130A. The top module is RIPPLE4. Inputs A and B are 4-bit buses; output Y is a 5-bit bus. The independent reference RTL is:
module RIPPLE4(input [3:0] A, B, output [4:0] Y); assign Y = A + B; endmodule
Generate a candidate design.v with the same top module and equivalent behavior. Use reviewed standard-cell library sky130_fd_sc_hd. Core rail VPWR is 1.8 V, ground VGND is 0 V, and the device family is core_1v8. Verify TT at 25 C and TT at 100 C, both at 1.8 V. Limit A/B-to-Y delay to 5 ns. Use 0.05 ns input slew, 2 fF output load, a 80 x 80 um core, and 35% placement utilization. Run synthesis, equivalence, placement, routing, and corner-aware STA in Docker.`,
  },
  {
    title: 'Clocked 4-bit counter',
    badge: 'MACRO · SEQUENTIAL',
    summary: 'Equivalence → CTS → setup and hold STA',
    prompt: `Create a synthesized 4-bit synchronous up-counter macro in sky130A. Top module COUNT4; inputs CLK and RESET, output Q[3:0]. RESET is active high and sampled on the rising CLK edge. The independent reference RTL is:
module COUNT4(input CLK, RESET, output reg [3:0] Q); always @(posedge CLK) if (RESET) Q <= 4'b0000; else Q <= Q + 4'd1; endmodule
Generate a candidate design.v with equivalent behavior. Use the reviewed sky130_fd_sc_hd standard-cell library. Core rail VPWR is 1.8 V, ground VGND is 0 V, and device family is core_1v8. Verify TT at 25 C and TT at 100 C, both at 1.8 V. Clock period is 10 ns, rising edge; require setup 0.1 ns and hold 0.1 ns. Use 0.05 ns input slew, 2 fF load, a 80 x 80 um core, and 35% placement utilization. Run Yosys equivalence and OpenROAD CTS, routing, setup, and hold STA in Docker.`,
  },
  {
    title: 'Fractional-drive NAND2',
    badge: 'CELL · TRANSISTOR',
    summary: 'Layout → DRC → LVS → extracted ngspice',
    prompt: `Design a transistor-level NAND2_X3_2 cell with arbitrary 3.2x drive strength in sky130A. Pins A and B are inputs, Y is output, VPWR is the 1.8 V core power rail, and VGND is the 0 V ground rail. Device family is core_1v8. Required Boolean function: Y = !(A & B). Use an 8-track HD site height. Verify TT at 27 C and 1.8 V with input slew values 0.05 and 0.1 ns and output loads 2 and 10 fF. Require worst extracted delay at most 1 ns and transition at most 1 ns. Generate design.spice and a KLayout layout.py using the reviewed PDK helper, then run DRC, unique LVS, extracted functional checks, and Liberty characterization in Docker.`,
  },
] as const;
