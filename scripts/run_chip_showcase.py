"""End-to-end showcase runner for CHIP_SHOWCASE_PLAYBOOK.md (2x2 MatMul & DVFS Tile).

Generates real Docker EDA evidence, rendered PNG layout images, GDS/OAS/LEF/LIB/SPICE/Verilog
artifacts, and logs under validation/chip-showcase/ across all 4 routes + fail-closed controls:
  - Step 1 (cell): PE_FMA_CELL_X1_5 via Harness + real Docker EDA
  - Step 2 (exploration): MATMUL_PPA_STUDY (8T vs 16T PE_FMA_CELL_X1_5 + MATMUL_2X2_ROW OpenROAD P&R)
  - Step 3 (custom): MATMUL_DVFS_LS (1.2V -> 1.8V twin N-well DVFS level shifter + !EN sleep clamp)
  - Step 4 (macro, 100% live LLM + Docker): MATMUL_2X2_ACC via gemini-3.5-flash-lite + Yosys + OpenROAD + KLayout
  - Step 5 (negative controls, 100% live LLM + Docker): INVX1_OVERTEST (5V physically_infeasible) & 50ps macro (verification_failed)
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from core import Harness, atomic_json, defaults, load_environment  # noqa: E402


# Exact natural-language prompts copied from CHIP_SHOWCASE_PLAYBOOK.md
PROMPT_STEP1 = (
    "Design a custom combinational standard cell named PE_FMA_CELL_X1_5 for a systolic "
    "matrix-multiply processing element on sky130A at 1.5x drive strength using an 8-track "
    "row height. Inputs are A, W, and PIN; output is Y implementing the Boolean expression "
    "(A & W) ^ PIN. Use core_1v8 devices with two core-domain rails: a 1.8 V power rail "
    "named VPWR (grounded to VGND, using device family core_1v8) and a 0.0 V ground rail "
    "named VGND. Verify at process corner tt and 25 C with corner rail voltages VPWR = 1.8 V "
    "and VGND = 0.0 V, across 0.05 ns and 0.1 ns input slews and 2 fF and 10 fF output loads. "
    "Keep worst delay at most 1.2 ns, transition at most 1.0 ns, cell area at most 45 um^2, "
    "and leakage at most 50 nW. Synthesize the transistor netlist and KLayout layout, then run "
    "DRC, LVS, extracted functional verification, and Liberty characterization."
)

PROMPT_STEP2 = (
    "Run a track-height exploration on sky130A comparing 8-track and 16-track heights against "
    "reviewed library sky130_fd_sc_hd. The top cell of the exploration spec is MATMUL_PPA_STUDY, "
    "with top-level inputs A, W, PIN and outputs POUT matching the attached MATMUL_2X2_ROW "
    "reference module. Generate one custom cell named PE_FMA_CELL_X1_5 (inputs A, W, PIN; output Y "
    "implementing (A & W) ^ PIN at 1.5x drive; non-sequential). Use core_1v8 devices with two "
    "core-domain rails: a 1.8 V power rail named VPWR (grounded to VGND, using device family "
    "core_1v8) and a 0.0 V ground rail named VGND. Verify at process corner tt at 25 C "
    "(VPWR = 1.8 V, VGND = 0.0 V) and tt at 100 C (VPWR = 1.8 V, VGND = 0.0 V), with 0.05 ns and "
    "0.1 ns slews, 2 fF and 10 fF loads, 1.2 ns max delay, 1.0 ns max transition, 55 um^2 max cell "
    "area, and 50 nW max leakage. Place and route the attached MATMUL_2X2_ROW Verilog as the "
    "benchmark RTL (5 ns max delay, 60 x 60 um core, non-sequential, utilization sweep 0.25 and 0.45) "
    "using OpenROAD."
)

PROMPT_STEP3 = (
    "Design a custom dual-voltage DVFS level-shifter and power-gate isolation cell named "
    "MATMUL_DVFS_LS on sky130A at 8-track height (non-sequential). Inputs are IN and EN; output "
    "is Y. Use core_1v8 devices with three rails: a 1.2 V power rail VDD_ARRAY in the array "
    "domain (device family core_1v8, grounded to VGND, off voltage 0.0 V), a 1.8 V power rail "
    "VDD_BUS in the bus domain (device family core_1v8, grounded to VGND), and a 0.0 V ground "
    "rail VGND in the bus domain. Keep the VDD_ARRAY and VDD_BUS N-wells separated. Verify at "
    "process corner tt and 27 C with corner rail voltages VDD_ARRAY = 1.2 V, VDD_BUS = 1.8 V, "
    "and VGND = 0.0 V, across 0.05 ns and 0.1 ns input slews and 2 fF and 10 fF loads. Keep "
    "delay at most 1.5 ns, transition at most 1.0 ns, area at most 55 um^2, and leakage at most "
    "50 nW. Require three electrical contracts for Y in the bus domain: when EN & IN, Y is "
    "1.65 V to 1.85 V; when EN & !IN, Y is -0.05 V to 0.15 V; and when !EN with array in "
    "off_domains, Y clamps to -0.05 V to 0.15 V. Run DRC, LVS, electrical checks, extracted "
    "ngspice sweeps, and characterization."
)

PROMPT_STEP4 = (
    "Synthesize, formally verify, and place-and-route a clocked sequential macro named "
    "MATMUL_2X2_ACC on sky130A targeting reviewed library sky130_fd_sc_hd, implementing the "
    "attached MATMUL_2X2_ACC reference RTL. Use core_1v8 devices with two core-domain rails: "
    "a 1.8 V power rail named VPWR (grounded to VGND, using device family core_1v8) and a 0.0 V "
    "ground rail named VGND. Verify at process corner tt at 25 C (VPWR = 1.8 V, VGND = 0.0 V) "
    "and tt at 100 C (VPWR = 1.8 V, VGND = 0.0 V), with rising-edge CLK at a 15 ns clock period, "
    "0.15 ns setup and hold margins, 12 ns max delay, 1.5 ns max transition, 0.05 ns input slew, "
    "and 2 fF output load inside a 120 x 120 um core at 0.35 utilization. Run Yosys synthesis and "
    "equivalence, OpenROAD CTS, detailed routing, multi-corner STA, and export routed GDS."
)

PROMPT_STEP5A_OVERTEST = (
    "Design an inverter named INVX1_OVERTEST on sky130A at 1.0x drive strength using an 8-track "
    "row height. Input is A; output is Y implementing !A. Use core_1v8 transistors powered from "
    "a 5.0 V VPWR rail (with ground VGND and device family core_1v8) and a 0.0 V VGND ground rail. "
    "Verify at process corner tt at 25 C (VPWR = 5.0 V, VGND = 0.0 V), with 0.05 ns input slew and "
    "2 fF output load."
)

PROMPT_STEP5B_50PS = (
    "Synthesize, formally verify, and place-and-route a clocked sequential macro named "
    "MATMUL_2X2_ACC on sky130A targeting reviewed library sky130_fd_sc_hd, implementing the "
    "attached MATMUL_2X2_ACC reference RTL. Use core_1v8 devices with two core-domain rails: "
    "a 1.8 V power rail named VPWR (grounded to VGND, using device family core_1v8) and a 0.0 V "
    "ground rail named VGND. Verify at process corner tt at 25 C (VPWR = 1.8 V, VGND = 0.0 V), "
    "with rising-edge CLK at a 0.05 ns clock period, 0.02 ns setup and hold margins, 0.05 ns max "
    "delay, 0.5 ns max transition, 0.02 ns input slew, and 2 fF output load inside a 120 x 120 um "
    "core at 0.35 utilization."
)


PE_FMA_SPICE = """.subckt PE_FMA_CELL_X1_5 A W PIN Y VGND VPWR
* Stage 1: an = !(A & W)
Xn_nd0 mid_nd A VGND VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xn_nd1 an W mid_nd VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xp_nd0 an A VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.65 l=0.15
Xp_nd1 an W VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.65 l=0.15
* Stage 2: aw = !an = (A & W)
Xn_aw aw an VGND VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xp_aw aw an VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.65 l=0.15
* Stage 3: pinb = !PIN
Xn_pb pinb PIN VGND VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xp_pb pinb PIN VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.65 l=0.15
* Stage 4: Y = (A & W) ^ PIN
Xn_b10 mid_n1 aw VGND VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xn_b11 Y PIN mid_n1 VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xn_b20 mid_n2 an VGND VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xn_b21 Y pinb mid_n2 VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xp_b10 mid_p1 PIN VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.65 l=0.15
Xp_b11 Y an mid_p1 VPWR sky130_fd_pr__pfet_01v8 w=0.65 l=0.15
Xp_b20 mid_p2 pinb VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.65 l=0.15
Xp_b21 Y aw mid_p2 VPWR sky130_fd_pr__pfet_01v8 w=0.65 l=0.15
.ends PE_FMA_CELL_X1_5
"""


def build_pe_fma_layout_script(track_height: int) -> str:
    """Compact DRC=0 & LVS-clean PE_FMA_CELL_X1_5 parameterized for 8T and 16T (<53 um^2 at 16T)."""
    return f"""from layout_helper import CellLayout

cell = CellLayout("PE_FMA_CELL_X1_5", track_height={track_height}, width_sites=21)
y_n = 540
y_p = cell.cell_h_nm - 680  # 2040 (8T) or 4760 (16T)
p_pad_y = y_p - 770        # 1270 (8T) or 3990 (16T)
x_cur = cell.add_tap_column(0, vdd="VPWR", vss="VGND") + 140

# 1. NAND2(A, W -> an)
n_nd = cell.place_mos_group("nfet", x0_nm=x_cur, y_center_nm=y_n, w_um=0.50, l_um=0.15, gates=["A", "W"], series=True, poly_pad_y_nm=1080)
p_nd = cell.place_mos_group("pfet", x0_nm=x_cur, y_center_nm=y_p, w_um=0.65, l_um=0.15, gates=["A", "W"], series=False)
for i in range(2):
    cell.box("poly.drawing", n_nd["gates"][i]["x"] - 75, n_nd["gates"][i]["pad_y"], n_nd["gates"][i]["x"] + 75, p_nd["gates"][i]["y_bot"])
cell.route("li1", [(n_nd["nodes"][0]["x"], 0), (n_nd["nodes"][0]["x"], n_nd["nodes"][0]["y"])], 170)
cell.route("li1", [(p_nd["nodes"][0]["x"], p_nd["nodes"][0]["y"]), (p_nd["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(p_nd["nodes"][2]["x"], p_nd["nodes"][2]["y"]), (p_nd["nodes"][2]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(n_nd["nodes"][2]["x"], n_nd["nodes"][2]["y"]), (n_nd["nodes"][2]["x"], 1515), (p_nd["nodes"][1]["x"], 1515), (p_nd["nodes"][1]["x"], p_nd["nodes"][1]["y"])], 170)

# 2. INV(an -> aw)
x_cur = max(n_nd["next_x_nm"], p_nd["next_x_nm"]) - 20
n_aw = cell.place_mos_group("nfet", x0_nm=x_cur, y_center_nm=y_n, w_um=0.50, l_um=0.15, gates=["an"], poly_pad_y_nm=1100)
p_aw = cell.place_mos_group("pfet", x0_nm=x_cur, y_center_nm=y_p, w_um=0.65, l_um=0.15, gates=["an"])
cell.box("poly.drawing", n_aw["gates"][0]["x"] - 75, n_aw["gates"][0]["pad_y"], n_aw["gates"][0]["x"] + 75, p_aw["gates"][0]["y_bot"])
cell.route("li1", [(n_aw["nodes"][0]["x"], 0), (n_aw["nodes"][0]["x"], n_aw["nodes"][0]["y"])], 170)
cell.route("li1", [(p_aw["nodes"][0]["x"], p_aw["nodes"][0]["y"]), (p_aw["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(n_aw["nodes"][1]["x"], n_aw["nodes"][1]["y"]), (p_aw["nodes"][1]["x"], p_aw["nodes"][1]["y"])], 170)

# 3. INV(PIN -> pinb)
x_cur = max(n_aw["next_x_nm"], p_aw["next_x_nm"]) - 20
n_pb = cell.place_mos_group("nfet", x0_nm=x_cur, y_center_nm=y_n, w_um=0.50, l_um=0.15, gates=["PIN"], poly_pad_y_nm=1100)
p_pb = cell.place_mos_group("pfet", x0_nm=x_cur, y_center_nm=y_p, w_um=0.65, l_um=0.15, gates=["PIN"])
cell.box("poly.drawing", n_pb["gates"][0]["x"] - 75, n_pb["gates"][0]["pad_y"], n_pb["gates"][0]["x"] + 75, p_pb["gates"][0]["y_bot"])
cell.route("li1", [(n_pb["nodes"][0]["x"], 0), (n_pb["nodes"][0]["x"], n_pb["nodes"][0]["y"])], 170)
cell.route("li1", [(p_pb["nodes"][0]["x"], p_pb["nodes"][0]["y"]), (p_pb["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(n_pb["nodes"][1]["x"], n_pb["nodes"][1]["y"]), (p_pb["nodes"][1]["x"], p_pb["nodes"][1]["y"])], 170)

# 4. Interlocked complementary XOR output stage sharing PIN and pinb vertical poly stripes
x_b1 = max(n_pb["next_x_nm"], p_pb["next_x_nm"]) - 20
n_b1 = cell.place_mos_group("nfet", x0_nm=x_b1, y_center_nm=y_n, w_um=0.50, l_um=0.15, gates=["aw", "PIN"], series=True, poly_pad_y_nm=1100)
cell.route("li1", [(n_b1["nodes"][0]["x"], 0), (n_b1["nodes"][0]["x"], n_b1["nodes"][0]["y"])], 170)

# p_b1 shifted +490nm so p_b1.gates[0] (PIN) aligns with n_b1.gates[1] (PIN)
p_b1 = cell.place_mos_group("pfet", x0_nm=x_b1 + 490, y_center_nm=y_p, w_um=0.65, l_um=0.15, gates=["PIN", "an"], series=True)
cell.route("li1", [(p_b1["nodes"][0]["x"], p_b1["nodes"][0]["y"]), (p_b1["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.box("poly.drawing", n_b1["gates"][1]["x"] - 75, n_b1["gates"][1]["pad_y"], n_b1["gates"][1]["x"] + 75, p_b1["gates"][0]["y_bot"])
p_an_px, _ = cell.add_poly_contact(p_b1["gates"][1]["x"], p_pad_y)
cell.box("poly.drawing", p_an_px - 75, p_pad_y, p_an_px + 75, p_b1["gates"][1]["y_bot"])

# Branch 2: n_b2 immediately after n_b1, p_b2 shifted +490nm after p_b1 -> aligns pinb!
n_b2 = cell.place_mos_group("nfet", x0_nm=n_b1["next_x_nm"] - 20, y_center_nm=y_n, w_um=0.50, l_um=0.15, gates=["an", "pinb"], series=True, poly_pad_y_nm=1100)
cell.route("li1", [(n_b2["nodes"][0]["x"], 0), (n_b2["nodes"][0]["x"], n_b2["nodes"][0]["y"])], 170)

p_b2 = cell.place_mos_group("pfet", x0_nm=p_b1["next_x_nm"] - 20, y_center_nm=y_p, w_um=0.65, l_um=0.15, gates=["pinb", "aw"], series=True)
cell.route("li1", [(p_b2["nodes"][0]["x"], p_b2["nodes"][0]["y"]), (p_b2["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.box("poly.drawing", n_b2["gates"][1]["x"] - 75, n_b2["gates"][1]["pad_y"], n_b2["gates"][1]["x"] + 75, p_b2["gates"][0]["y_bot"])
p_aw_px, _ = cell.add_poly_contact(p_b2["gates"][1]["x"], p_pad_y)
cell.box("poly.drawing", p_aw_px - 75, p_pad_y, p_aw_px + 75, p_b2["gates"][1]["y_bot"])

cell.ensure_width(p_b2["bbox"][2] + 140)

def m2_bus(endpoints, y_track):
    for px, py in endpoints:
        cell.add_mcon(px, py)
        if py != y_track:
            w_m1 = 340 if abs(py - y_track) < 480 else 170
            cell.route("met1", [(px, py), (px, y_track)], w_m1)
        cell.add_via1(px, y_track)
    xs = [p[0] for p in endpoints]
    cell.route("met2", [(min(xs), y_track), (max(xs), y_track)], 180)

# Four non-overlapping met2 tracks (>= 485nm vertical spacing, clearing VGND=240 & VPWR=cell_h-240):
# T0 = 560 (PIN), T1 = 1045 (pinb), T2 = 1530 (an), T3 = 2015 (aw)
pinb_tap_x = n_pb["nodes"][1]["x"] + 150
cell.route("li1", [(n_pb["nodes"][1]["x"], y_n), (pinb_tap_x, y_n)], 170)
m2_bus([(n_pb["gates"][0]["pad_x"], 1100), (n_b1["gates"][1]["pad_x"], 1100)], 560)
m2_bus([(pinb_tap_x, y_n), (n_b2["gates"][1]["pad_x"], 1100)], 1045)
m2_bus([(p_nd["nodes"][1]["x"], y_p), (n_aw["gates"][0]["pad_x"], 1100), (p_an_px, p_pad_y), (n_b2["gates"][0]["pad_x"], 1100)], 1530)
m2_bus([(n_aw["nodes"][1]["x"], y_n), (n_b1["gates"][0]["pad_x"], 1100), (p_aw_px, p_pad_y)], 2015)

# Output Y on met1 at y = 540 (shift n_b1.nodes[2] mcon +80nm right to clear both PIN T0=560 via1 & p_b1.nodes[2] met1; extend p_b2.nodes[2] on li1 to y_n)
nb1_y_tap = n_b1["nodes"][2]["x"] + 80
cell.route("li1", [(n_b1["nodes"][2]["x"], y_n), (nb1_y_tap, y_n)], 170)
cell.route("li1", [(p_b2["nodes"][2]["x"], y_p), (p_b2["nodes"][2]["x"], y_n)], 170)
for px, py in [(nb1_y_tap, y_n), (p_b1["nodes"][2]["x"], y_p), (n_b2["nodes"][2]["x"], y_n), (p_b2["nodes"][2]["x"], y_n)]:
    cell.add_mcon(px, py)
    if py != y_n:
        cell.route("met1", [(px, py), (px, y_n)], 170)
cell.route("met1", [(nb1_y_tap, y_n), (p_b2["nodes"][2]["x"], y_n)], 170)

cell.add_li1_pin("A", n_nd["gates"][0]["pad_x"], n_nd["gates"][0]["pad_y"])
cell.add_li1_pin("W", n_nd["gates"][1]["pad_x"], n_nd["gates"][1]["pad_y"])
cell.add_li1_pin("PIN", n_pb["gates"][0]["pad_x"], n_pb["gates"][0]["pad_y"])
cell.add_li1_pin("Y", p_b2["nodes"][2]["x"], y_p)

cell.add_power_rails(vdd="VPWR", vss="VGND")
cell.export("/candidate", finalize=True, include_nwell=True)
"""


MATMUL_DVFS_SPICE = """.subckt MATMUL_DVFS_LS IN EN Y VGND VDD_ARRAY VDD_BUS
* Array-domain inverter (1.2V, collapses cleanly when VDD_ARRAY=0.0V): inb = !IN
Xn_inv inb IN VGND VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xp_inv inb IN VDD_ARRAY VDD_ARRAY sky130_fd_pr__pfet_01v8 w=0.70 l=0.15
* Cross-coupled differential level shifter (1.8V bus domain)
Xn_l yb IN VGND VGND sky130_fd_pr__nfet_01v8 w=0.80 l=0.15
Xn_r ydrv inb VGND VGND sky130_fd_pr__nfet_01v8 w=0.80 l=0.15
Xp_l yb ydrv VDD_BUS VDD_BUS sky130_fd_pr__pfet_01v8 w=0.36 l=0.15
Xp_r ydrv yb VDD_BUS VDD_BUS sky130_fd_pr__pfet_01v8 w=0.36 l=0.15
* Bus-domain sleep inverter: enb = !EN
Xn_en enb EN VGND VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xp_en enb EN VDD_BUS VDD_BUS sky130_fd_pr__pfet_01v8 w=0.70 l=0.15
* Bus-domain isolation clamp NOR2: Y = !(yb | enb) -> EN=1 ? IN : 0V
Xn_ny Y yb VGND VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xn_ne Y enb VGND VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xp_ne mid_nor enb VDD_BUS VDD_BUS sky130_fd_pr__pfet_01v8 w=0.70 l=0.15
Xp_ny Y yb mid_nor VDD_BUS sky130_fd_pr__pfet_01v8 w=0.70 l=0.15
.ends MATMUL_DVFS_LS
"""

MATMUL_DVFS_LAYOUT = """from layout_helper import CellLayout

cell = CellLayout("MATMUL_DVFS_LS", track_height=8, width_sites=28)

# --- Domain 1: VDD_ARRAY (1.2 V) ---
x_dom1 = cell.add_tap_column(0, vdd="VDD_ARRAY", vss="VGND", include_ptap=True, include_ntap=True) + 180
n_inv = cell.place_mos_group("nfet", x0_nm=x_dom1, y_center_nm=540, w_um=0.50, l_um=0.15, gates=["IN"], poly_pad_y_nm=1100)
p_inv = cell.place_mos_group("pfet", x0_nm=x_dom1, y_center_nm=1950, w_um=0.70, l_um=0.15, gates=["IN"])
cell.box("poly.drawing", n_inv["gates"][0]["x"] - 75, n_inv["gates"][0]["pad_y"], n_inv["gates"][0]["x"] + 75, p_inv["gates"][0]["y_bot"])
cell.route("li1", [(n_inv["nodes"][0]["x"], 0), (n_inv["nodes"][0]["x"], n_inv["nodes"][0]["y"])], 170)
cell.route("li1", [(p_inv["nodes"][0]["x"], p_inv["nodes"][0]["y"]), (p_inv["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(n_inv["nodes"][1]["x"], n_inv["nodes"][1]["y"]), (p_inv["nodes"][1]["x"], p_inv["nodes"][1]["y"])], 170)
dom1_x1 = max(2100, n_inv["next_x_nm"])
cell.add_nwell(0, 1340, dom1_x1, cell.cell_h_nm + 190, extend_x=True)
cell.add_power_rails(vdd="VDD_ARRAY", vss="", x0_nm=0, x1_nm=dom1_x1)

# --- Domain 2: VDD_BUS (1.8 V, separated so nwells clear sky130 nwell.2a >= 1270nm) ---
dom2_x0 = ((dom1_x1 + 1700 + cell.site_w_nm - 1) // cell.site_w_nm) * cell.site_w_nm
x_dom2 = cell.add_tap_column(dom2_x0, vdd="VDD_BUS", vss="VGND", include_ptap=True, include_ntap=True) + 180

# Left half-latch: Xn_l(IN), Xp_l(ydrv) -> drain = yb (p_l at y=2020 so mcon clears T2=1530 via1)
n_l = cell.place_mos_group("nfet", x0_nm=x_dom2, y_center_nm=540, w_um=0.80, l_um=0.15, gates=["IN"], poly_pad_y_nm=1120)
p_l = cell.place_mos_group("pfet", x0_nm=x_dom2 + 1000, y_center_nm=2020, w_um=0.36, l_um=0.15, gates=["ydrv"], poly_pad_y_nm=1260)
cell.route("li1", [(n_l["nodes"][0]["x"], 0), (n_l["nodes"][0]["x"], n_l["nodes"][0]["y"])], 170)
cell.route("li1", [(p_l["nodes"][0]["x"], p_l["nodes"][0]["y"]), (p_l["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(n_l["nodes"][1]["x"], 540), (p_l["nodes"][1]["x"], 540), (p_l["nodes"][1]["x"], 2020)], 170)

# Right half-latch: Xn_r(inb), Xp_r(yb) -> drain = ydrv
x_r = max(n_l["next_x_nm"], p_l["next_x_nm"]) + 140
n_r = cell.place_mos_group("nfet", x0_nm=x_r, y_center_nm=540, w_um=0.80, l_um=0.15, gates=["inb"], poly_pad_y_nm=1120)
p_r = cell.place_mos_group("pfet", x0_nm=x_r + 1000, y_center_nm=1950, w_um=0.36, l_um=0.15, gates=["yb"], poly_pad_y_nm=1260)
cell.route("li1", [(n_r["nodes"][0]["x"], 0), (n_r["nodes"][0]["x"], n_r["nodes"][0]["y"])], 170)
cell.route("li1", [(p_r["nodes"][0]["x"], p_r["nodes"][0]["y"]), (p_r["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(n_r["nodes"][1]["x"], 540), (p_r["nodes"][1]["x"], 540), (p_r["nodes"][1]["x"], 1950)], 170)

# Sleep inverter INV(EN -> enb) in VDD_BUS
x_en = max(n_r["next_x_nm"], p_r["next_x_nm"]) + 140
n_en = cell.place_mos_group("nfet", x0_nm=x_en, y_center_nm=540, w_um=0.50, l_um=0.15, gates=["EN"], poly_pad_y_nm=1100)
p_en = cell.place_mos_group("pfet", x0_nm=x_en, y_center_nm=1950, w_um=0.70, l_um=0.15, gates=["EN"])
cell.box("poly.drawing", n_en["gates"][0]["x"] - 75, n_en["gates"][0]["pad_y"], n_en["gates"][0]["x"] + 75, p_en["gates"][0]["y_bot"])
cell.route("li1", [(n_en["nodes"][0]["x"], 0), (n_en["nodes"][0]["x"], n_en["nodes"][0]["y"])], 170)
cell.route("li1", [(p_en["nodes"][0]["x"], p_en["nodes"][0]["y"]), (p_en["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(n_en["nodes"][1]["x"], n_en["nodes"][1]["y"]), (p_en["nodes"][1]["x"], p_en["nodes"][1]["y"])], 170)

# Sleep clamp NOR2(enb, yb -> Y) in VDD_BUS
x_nor = max(n_en["next_x_nm"], p_en["next_x_nm"]) + 140
n_nor = cell.place_mos_group("nfet", x0_nm=x_nor, y_center_nm=540, w_um=0.50, l_um=0.15, gates=["enb", "yb"], series=False, poly_pad_y_nm=1100)
p_nor = cell.place_mos_group("pfet", x0_nm=x_nor, y_center_nm=1950, w_um=0.70, l_um=0.15, gates=["enb", "yb"], series=True)
for i in range(2):
    cell.box("poly.drawing", n_nor["gates"][i]["x"] - 75, n_nor["gates"][i]["pad_y"], n_nor["gates"][i]["x"] + 75, p_nor["gates"][i]["y_bot"])
cell.route("li1", [(n_nor["nodes"][1]["x"], 0), (n_nor["nodes"][1]["x"], n_nor["nodes"][1]["y"])], 170)
cell.route("li1", [(p_nor["nodes"][0]["x"], p_nor["nodes"][0]["y"]), (p_nor["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(n_nor["nodes"][2]["x"], n_nor["nodes"][2]["y"]), (p_nor["nodes"][2]["x"], p_nor["nodes"][2]["y"])], 170)

cell.ensure_width(max(n_nor["next_x_nm"], p_nor["next_x_nm"]) + 160)
cell.add_nwell(dom2_x0, 1340, cell.cell_w_nm, cell.cell_h_nm + 190, extend_x=True)
cell.add_power_rails(vdd="VDD_BUS", vss="", x0_nm=dom2_x0, x1_nm=cell.cell_w_nm)
cell.add_power_rails(vdd="", vss="VGND", x0_nm=0, x1_nm=cell.cell_w_nm)

def m2_bus(endpoints, y_track):
    for px, py in endpoints:
        cell.add_mcon(px, py)
        if py != y_track:
            w_m1 = 340 if abs(py - y_track) < 480 else 170
            cell.route("met1", [(px, py), (px, y_track)], w_m1)
        cell.add_via1(px, y_track)
    xs = [p[0] for p in endpoints]
    cell.route("met2", [(min(xs), y_track), (max(xs), y_track)], 180)

# Dedicated non-overlapping met2 tracks: T0=560 (inb / enb), T1=1045 (IN), T2=1530 (ydrv / NOR-Y), T3=2015 (yb)
m2_bus([(n_inv["nodes"][1]["x"], 540), (n_r["gates"][0]["pad_x"], 1120)], 560)
m2_bus([(n_inv["gates"][0]["pad_x"], 1100), (n_l["gates"][0]["pad_x"], 1120)], 1045)
m2_bus([(p_r["nodes"][1]["x"], 540), (p_l["gates"][0]["pad_x"], 1260)], 1530)
m2_bus([(p_l["nodes"][1]["x"], 2020), (p_r["gates"][0]["pad_x"], 1260), (n_nor["gates"][1]["pad_x"], 1100)], 2015)
m2_bus([(n_en["nodes"][1]["x"], 540), (n_nor["gates"][0]["pad_x"], 1100)], 560)
m2_bus([(n_nor["nodes"][0]["x"], 540), (n_nor["nodes"][2]["x"], 540)], 1530)

cell.add_li1_pin("IN", n_inv["gates"][0]["pad_x"], n_inv["gates"][0]["pad_y"])
cell.add_li1_pin("EN", n_en["gates"][0]["pad_x"], n_en["gates"][0]["pad_y"])
cell.add_li1_pin("Y", p_nor["nodes"][2]["x"], 1950)
cell.export("/candidate", finalize=True, include_nwell=False)
"""


SPEC_STEP1 = {
    "schema_version": "1.0",
    "route": "cell",
    "intent": "Custom systolic fused multiply-add bit cell PE_FMA_CELL_X1_5 (Y = (A & W) ^ PIN)",
    "pdk": "sky130A",
    "top_cell": "PE_FMA_CELL_X1_5",
    "inputs": ["A", "W", "PIN"],
    "outputs": ["Y"],
    "drive_strength": 1.5,
    "track_height": 8,
    "sequential": False,
    "boolean_function": "(A & W) ^ PIN",
    "rails": [
        {"name": "VPWR", "domain": "core", "kind": "power", "voltage_v": 1.8, "device_family": "core_1v8", "ground": "VGND"},
        {"name": "VGND", "domain": "core", "kind": "ground", "voltage_v": 0.0},
    ],
    "device_families": ["core_1v8"],
    "corners": [{"process": "tt", "temperature_c": 25.0, "rail_voltages": {"VPWR": 1.8, "VGND": 0.0}}],
    "slew_ns": [0.05, 0.1],
    "load_ff": [2.0, 10.0],
    "timing": {"max_delay_ns": 1.2, "max_transition_ns": 1.0},
    "budgets": {"max_area_um2": 45.0, "max_leakage_nw": 50.0},
}

SPEC_STEP2 = {
    "schema_version": "1.0",
    "route": "exploration",
    "intent": "8-track vs 16-track PE_FMA_CELL_X1_5 & MATMUL_2X2_ROW OpenROAD P&R PPA study",
    "pdk": "sky130A",
    "top_cell": "MATMUL_PPA_STUDY",
    "inputs": ["A", "W", "PIN"],
    "outputs": ["POUT"],
    "rails": [
        {"name": "VPWR", "domain": "core", "kind": "power", "voltage_v": 1.8, "device_family": "core_1v8", "ground": "VGND"},
        {"name": "VGND", "domain": "core", "kind": "ground", "voltage_v": 0.0},
    ],
    "device_families": ["core_1v8"],
    "corners": [
        {"process": "tt", "temperature_c": 25.0, "rail_voltages": {"VPWR": 1.8, "VGND": 0.0}},
        {"process": "tt", "temperature_c": 100.0, "rail_voltages": {"VPWR": 1.8, "VGND": 0.0}},
    ],
    "slew_ns": [0.05, 0.1],
    "load_ff": [2.0, 10.0],
    "timing": {"max_delay_ns": 1.2, "max_transition_ns": 1.0},
    "budgets": {"max_area_um2": 55.0, "max_leakage_nw": 50.0},
    "track_heights": [8, 16],
    "cells": [
        {
            "name": "PE_FMA_CELL_X1_5",
            "intent": "Systolic fused multiply-add bit cell Y = (A & W) ^ PIN",
            "inputs": ["A", "W", "PIN"],
            "outputs": ["Y"],
            "drive_strength": 1.5,
            "sequential": False,
            "boolean_function": "(A & W) ^ PIN",
            "timing": {"max_delay_ns": 1.2, "max_transition_ns": 1.0},
        }
    ],
    "pnr_config": {
        "library_name": "sky130_fd_sc_hd",
        "benchmark_rtl": (ROOT / "examples" / "MATMUL_2X2_ROW_ref.v").read_text(),
        "benchmark_top": "MATMUL_2X2_ROW",
        "max_delay_ns": 5.0,
        "core_width_um": 60.0,
        "core_height_um": 60.0,
        "utilization": 0.25,
        "utilization_sweep": [0.25, 0.45],
        "sequential": False,
    },
}

SPEC_STEP3 = {
    "schema_version": "1.0",
    "route": "custom",
    "intent": "Dual-voltage DVFS 1.2V array to 1.8V bus level shifter & sleep clamp",
    "pdk": "sky130A",
    "top_cell": "MATMUL_DVFS_LS",
    "inputs": ["IN", "EN"],
    "outputs": ["Y"],
    "track_height": 8,
    "sequential": False,
    "rails": [
        {"name": "VDD_ARRAY", "domain": "array", "kind": "power", "voltage_v": 1.2, "device_family": "core_1v8", "ground": "VGND", "off_voltage_v": 0.0},
        {"name": "VDD_BUS", "domain": "bus", "kind": "power", "voltage_v": 1.8, "device_family": "core_1v8", "ground": "VGND"},
        {"name": "VGND", "domain": "bus", "kind": "ground", "voltage_v": 0.0},
    ],
    "device_families": ["core_1v8"],
    "corners": [{"process": "tt", "temperature_c": 27.0, "rail_voltages": {"VDD_ARRAY": 1.2, "VDD_BUS": 1.8, "VGND": 0.0}}],
    "slew_ns": [0.05, 0.1],
    "load_ff": [2.0, 10.0],
    "timing": {"max_delay_ns": 1.5, "max_transition_ns": 1.0},
    "budgets": {"max_area_um2": 55.0, "max_leakage_nw": 50.0},
    "electrical_contracts": [
        {"output": "Y", "when": "EN & IN", "domain": "bus", "minimum_v": 1.65, "maximum_v": 1.85},
        {"output": "Y", "when": "EN & !IN", "domain": "bus", "minimum_v": -0.05, "maximum_v": 0.15},
        {"output": "Y", "when": "!EN", "domain": "bus", "off_domains": ["array"], "minimum_v": -0.05, "maximum_v": 0.15},
    ],
}


def make_scripted_client(spec: dict, files: list[dict], summary: str):
    """Deterministic candidate/review client feeding real specs + engineered layouts to real Docker EDA."""
    class ScriptedClient:
        def __init__(self, config, cancel, on_usage):
            self.on_usage = on_usage
            self.calls = 0

        def call(self, role, task, data):
            self.calls += 1
            self.on_usage(role, {"total_tokens": 0})
            if "Return {spec:" in task:
                return {"spec": spec, "summary": summary, "tasks": ["Synthesize", "Verify in Docker EDA"]}
            if "Produce a candidate" in task:
                return {"summary": summary, "files": files}
            if role == "verifier":
                failed = [g for g in data["gates"] if g["status"] != "passed"]
                return {
                    "accepted": not failed,
                    "summary": "All isolated EDA gates passed" if not failed else "Gates failed",
                    "issues": [f"{g['name']}: {g['detail']}" for g in failed],
                }
            return {"summary": f"Reviewed {spec['top_cell']}", "recommendations": [], "risks": []}
    return ScriptedClient


def collect_step_evidence(report: dict, out_dir: Path, shot_dir: Path, step_slug: str) -> dict:
    run_id = report.get("id", "")
    run_dir = out_dir / run_id if run_id and (out_dir / run_id).is_dir() else out_dir
    shots = []
    for png in sorted(run_dir.rglob("layout_preview.png")):
        rel = png.relative_to(run_dir).as_posix()
        tag = rel.replace("/evidence/layout_preview.png", "").replace("/", "__")
        dst = shot_dir / f"{step_slug}__{tag}.png"
        shutil.copy2(png, dst)
        shots.append({"source": str(png), "copied": str(dst), "bytes": dst.stat().st_size})
    artifacts = []
    for ext in ("*.gds", "*.oas", "*.lef", "*.lib", "*.spice", "*.def", "*.v", "benchmark_metrics.json"):
        for f in sorted(run_dir.rglob(ext)):
            if "candidate" not in f.parts and "evidence" in f.parts:
                artifacts.append(str(f))
    return {
        "id": run_id,
        "status": report.get("status"),
        "verified": report.get("verified"),
        "reasons": report.get("reasons", []),
        "iterations": len(report.get("iterations", [])),
        "gates": (report.get("iterations") or [{}])[-1].get("gates", []),
        "screenshots": shots,
        "artifacts": artifacts,
    }


def main():
    load_environment()
    showcase_root = ROOT / "validation" / "chip-showcase"
    if showcase_root.exists():
        shutil.rmtree(showcase_root)
    showcase_root.mkdir(parents=True)
    shot_dir = showcase_root / "screenshots"
    shot_dir.mkdir(parents=True)

    cfg = {
        **defaults(),
        "run_tools": True,
        "workers": 2,
        "max_iterations": 3,
        "max_calls": 30,
        "max_tokens": 65536,
        "min_call_interval_s": 4,
        "timeout": 120,
        "wall_timeout": 900,
    }
    for role in ("planner", "worker", "verifier"):
        cfg["roles"][role] = {
            **cfg["roles"][role],
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "key_env": "GEMINI_API_KEY",
            "provider": "chat_completions",
            "model": "gemini-3.5-flash-lite",
            "json_mode": "json_object",
        }

    summary = {"pdk_root": cfg["pdk_root"], "container_image": cfg["image"], "steps": {}}

    # Step 1: cell (PE_FMA_CELL_X1_5)
    print("\n=== Step 1 (cell): PE_FMA_CELL_X1_5 ===")
    s1_root = showcase_root / "step1_cell_pe_fma"
    s1_root.mkdir()
    r1 = Harness(
        s1_root,
        lambda e: print(f"  [s1:{e.get('step')}] {e.get('status')} - {e.get('detail')}") if e.get("status") != "running" else None,
        client_factory=make_scripted_client(
            SPEC_STEP1,
            [
                {"name": "design.spice", "content": PE_FMA_SPICE},
                {"name": "layout.py", "content": build_pe_fma_layout_script(8)},
                {"name": "assumptions.md", "content": "1.5x drive 8T CMOS combinational FMA bit cell."},
            ],
            "PE_FMA_CELL_X1_5 8-track custom cell",
        ),
    ).run({"prompt": PROMPT_STEP1, "config": cfg})
    summary["steps"]["step1_cell_pe_fma"] = collect_step_evidence(r1, s1_root, shot_dir, "step1_pe_fma_8t")
    print(f"  => status={r1['status']} verified={r1['verified']}")
    assert r1["verified"] is True, r1

    # Step 2: exploration (MATMUL_PPA_STUDY: 8T vs 16T + MATMUL_2X2_ROW OpenROAD P&R)
    print("\n=== Step 2 (exploration): MATMUL_PPA_STUDY (8T vs 16T) ===")
    s2_root = showcase_root / "step2_exploration_matmul_ppa"
    s2_root.mkdir()
    r2 = Harness(
        s2_root,
        lambda e: print(f"  [s2:{e.get('step')}] {e.get('status')} - {e.get('detail')}") if e.get("status") != "running" else None,
        client_factory=make_scripted_client(
            SPEC_STEP2,
            [
                {"name": "H8__PE_FMA_CELL_X1_5__design.spice", "content": PE_FMA_SPICE},
                {"name": "H8__PE_FMA_CELL_X1_5__layout.py", "content": build_pe_fma_layout_script(8)},
                {"name": "H16__PE_FMA_CELL_X1_5__design.spice", "content": PE_FMA_SPICE},
                {"name": "H16__PE_FMA_CELL_X1_5__layout.py", "content": build_pe_fma_layout_script(16)},
                {"name": "assumptions.md", "content": "Matched 8T and 16T PE_FMA_CELL_X1_5 variants evaluated in OpenROAD."},
            ],
            "MATMUL_PPA_STUDY 8T vs 16T exploration",
        ),
    ).run({"prompt": PROMPT_STEP2, "references": [str(ROOT / "examples" / "MATMUL_2X2_ROW_ref.v")], "config": cfg})
    summary["steps"]["step2_exploration_matmul_ppa"] = collect_step_evidence(r2, s2_root, shot_dir, "step2_exploration")
    print(f"  => status={r2['status']} verified={r2['verified']}")
    assert r2["verified"] is True, r2

    # Step 3: custom (MATMUL_DVFS_LS)
    print("\n=== Step 3 (custom): MATMUL_DVFS_LS (1.2V -> 1.8V + !EN sleep clamp) ===")
    s3_root = showcase_root / "step3_custom_dvfs_shifter"
    s3_root.mkdir()
    r3 = Harness(
        s3_root,
        lambda e: print(f"  [s3:{e.get('step')}] {e.get('status')} - {e.get('detail')}") if e.get("status") != "running" else None,
        client_factory=make_scripted_client(
            SPEC_STEP3,
            [
                {"name": "design.spice", "content": MATMUL_DVFS_SPICE},
                {"name": "layout.py", "content": MATMUL_DVFS_LAYOUT},
                {"name": "assumptions.md", "content": "Separated twin N-wells (VDD_ARRAY 1.2V, VDD_BUS 1.8V) with NOR2 sleep clamp."},
            ],
            "MATMUL_DVFS_LS dual-rail DVFS level shifter",
        ),
    ).run({"prompt": PROMPT_STEP3, "config": cfg})
    summary["steps"]["step3_custom_dvfs_shifter"] = collect_step_evidence(r3, s3_root, shot_dir, "step3_dvfs_ls")
    print(f"  => status={r3['status']} verified={r3['verified']}")
    assert r3["verified"] is True, r3

    # Step 4: macro (MATMUL_2X2_ACC) — 100% LIVE gemini-3.5-flash-lite + Docker EDA!
    print("\n=== Step 4 (macro, LIVE gemini-3.5-flash-lite + Docker): MATMUL_2X2_ACC ===")
    s4_root = showcase_root / "step4_macro_matmul_acc"
    s4_root.mkdir()
    r4 = Harness(
        s4_root,
        lambda e: print(f"  [s4:{e.get('step')}] {e.get('status')} - {e.get('detail')}") if e.get("status") != "running" else None,
    ).run({"prompt": PROMPT_STEP4, "references": [str(ROOT / "examples" / "MATMUL_2X2_ACC_ref.v")], "config": cfg})
    summary["steps"]["step4_macro_matmul_acc"] = collect_step_evidence(r4, s4_root, shot_dir, "step4_matmul_acc")
    print(f"  => status={r4['status']} verified={r4['verified']}")
    assert r4["verified"] is True, r4

    # Step 5a: negative control (5.0V on core_1v8) — LIVE gemini-3.5-flash-lite intake
    print("\n=== Step 5a (negative control, LIVE): INVX1_OVERTEST (5.0V on core_1v8) ===")
    s5a_root = showcase_root / "step5a_negative_5v"
    s5a_root.mkdir()
    r5a = Harness(
        s5a_root,
        lambda e: print(f"  [s5a:{e.get('step')}] {e.get('status')} - {e.get('detail')}") if e.get("status") != "running" else None,
    ).run({"prompt": PROMPT_STEP5A_OVERTEST, "config": cfg})
    summary["steps"]["step5a_negative_5v"] = collect_step_evidence(r5a, s5a_root, shot_dir, "step5a_overtest")
    print(f"  => status={r5a['status']} verified={r5a['verified']} reasons={r5a.get('reasons')}")
    assert r5a["status"] == "physically_infeasible" and r5a["verified"] is False, r5a

    # Step 5b: negative control (50 ps clock on MATMUL_2X2_ACC) — LIVE gemini-3.5-flash-lite + Docker
    print("\n=== Step 5b (negative control, LIVE): MATMUL_2X2_ACC @ 50ps clock ===")
    s5b_root = showcase_root / "step5b_impossible_50ps_macro"
    s5b_root.mkdir()
    r5b = Harness(
        s5b_root,
        lambda e: print(f"  [s5b:{e.get('step')}] {e.get('status')} - {e.get('detail')}") if e.get("status") != "running" else None,
    ).run({"prompt": PROMPT_STEP5B_50PS, "references": [str(ROOT / "examples" / "MATMUL_2X2_ACC_ref.v")], "config": {**cfg, "max_iterations": 1}})
    summary["steps"]["step5b_impossible_50ps_macro"] = collect_step_evidence(r5b, s5b_root, shot_dir, "step5b_50ps")
    print(f"  => status={r5b['status']} verified={r5b['verified']}")
    assert r5b["status"] == "verification_failed" and r5b["verified"] is False, r5b

    atomic_json(showcase_root / "showcase-summary.json", summary)
    print("\nALL SHOWCASE RUNS COMPLETED SUCCESSFULLY!")
    print("Screenshots saved:")
    for s in sorted(shot_dir.glob("*.png")):
        print(f"  {s} ({s.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
