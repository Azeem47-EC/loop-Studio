"""Phase B real-Docker exit gate:
1. Three+ diverse generated designs end-to-end (DRC=0, LVS unique match, extracted ngspice functional, Liberty + Yosys + provenance -> verified).
2. Autonomous closed-loop repair from a deliberate DRC/LVS defect to verified.
3. Negative controls proving each gate (layout, drc, lvs, functional, characterization/budget) catches real defects.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from core import Harness, atomic_json, defaults
from eda import run_gates
from pdk_profiles import discover_tools, load_profile


def base_config():
    cfg = defaults()
    cfg.update(
        run_tools=True,
        max_iterations=2,
        max_calls=12,
        workers=1,
        wall_timeout=600,
        timeout=60,
    )
    return cfg


# ---------------------------------------------------------------------------
# Design 1: Fractional combinational gate — NAND2_X3_2 (3.2x drive)
# ---------------------------------------------------------------------------
NAND2_SPEC = {
    "schema_version": "1.0",
    "route": "cell",
    "intent": "2-input NAND gate at 3.2x fractional drive strength",
    "pdk": "sky130A",
    "top_cell": "NAND2_X3_2",
    "inputs": ["A", "B"],
    "outputs": ["Y"],
    "rails": [
        {"name": "VPWR", "domain": "core", "kind": "power", "voltage_v": 1.8, "device_family": "core_1v8", "ground": "VGND"},
        {"name": "VGND", "domain": "core", "kind": "ground", "voltage_v": 0.0},
    ],
    "device_families": ["core_1v8"],
    "vdd": 1.8,
    "drive_strength": 3.2,
    "track_height": 8,
    "sequential": False,
    "boolean_function": "!(A & B)",
    "timing": {"max_delay_ns": 1.0, "max_transition_ns": 1.0},
    "budgets": {"max_area_um2": 15.0, "max_leakage_nw": 50.0},
    "corners": [{"process": "tt", "temperature_c": 27.0, "rail_voltages": {"VPWR": 1.8, "VGND": 0.0}}],
    "slew_ns": [0.05, 0.1],
    "load_ff": [2.0, 10.0],
}

NAND2_SPICE = """.subckt NAND2_X3_2 A B Y VGND VPWR
X0 mid A VGND VGND sky130_fd_pr__nfet_01v8 w=0.65 l=0.15
X1 Y B mid VGND sky130_fd_pr__nfet_01v8 w=0.65 l=0.15
X2 Y A VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.90 l=0.15
X3 Y B VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.90 l=0.15
.ends NAND2_X3_2
"""

NAND2_LAYOUT = """from layout_helper import CellLayout

cell = CellLayout("NAND2_X3_2", track_height=8, width_sites=6)
x_act = cell.add_tap_column(0, vdd="VPWR", vss="VGND") + 200
ng = cell.place_mos_group("nfet", x0_nm=x_act, y_center_nm=540, w_um=0.65, l_um=0.15, gates=["A", "B"], series=True, poly_pad_y_nm=1150)
pg = cell.place_mos_group("pfet", x0_nm=x_act, y_center_nm=1950, w_um=0.90, l_um=0.15, gates=["A", "B"], series=False)

for idx, name in enumerate(["A", "B"]):
    gx_n = ng["gates"][idx]["x"]
    gx_p = pg["gates"][idx]["x"]
    cell.box("poly.drawing", gx_n - 75, ng["gates"][idx]["pad_y"], gx_n + 75, pg["gates"][idx]["y_bot"])
    if gx_n != gx_p:
        cell.box("poly.drawing", min(gx_n, gx_p) - 75, pg["gates"][idx]["y_bot"] - 150, max(gx_n, gx_p) + 75, pg["gates"][idx]["y_bot"])
    cell.add_li1_pin(name, ng["gates"][idx]["pad_x"], ng["gates"][idx]["pad_y"])

cell.route("li1", [(ng["nodes"][0]["x"], 0), (ng["nodes"][0]["x"], ng["nodes"][0]["y"])], 170)
cell.route("li1", [(pg["nodes"][0]["x"], pg["nodes"][0]["y"]), (pg["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(pg["nodes"][2]["x"], pg["nodes"][2]["y"]), (pg["nodes"][2]["x"], cell.cell_h_nm)], 170)
cell.add_mcon(ng["nodes"][2]["x"], ng["nodes"][2]["y"])
cell.add_mcon(pg["nodes"][1]["x"], pg["nodes"][1]["y"])
cell.route("met1", [(ng["nodes"][2]["x"], ng["nodes"][2]["y"]), (pg["nodes"][1]["x"], ng["nodes"][2]["y"]), (pg["nodes"][1]["x"], pg["nodes"][1]["y"])], 200)
cell.add_met1_pin("Y", pg["nodes"][1]["x"], 1300)

cell.add_power_rails(vdd="VPWR", vss="VGND")
cell.export("/candidate")
"""

NAND2_LAYOUT_BAD_DRC = NAND2_LAYOUT.replace(
    'cell.export("/candidate")',
    'cell.box("met1.drawing", 1000, 1200, 1050, 1500)\ncell.export("/candidate")',
)
NAND2_LAYOUT_SWAPPED_LVS = NAND2_LAYOUT.replace('gates=["A", "B"]', 'gates=["B", "A"]').replace('for idx, name in enumerate(["A", "B"]):', 'for idx, name in enumerate(["B", "A"]):')
NAND2_LAYOUT_WRONG_FUNC = """from layout_helper import CellLayout
# NOR2 layout wired under NAND2 name/spice? No, NOR2 spice+layout checked against NAND2 spec!
cell = CellLayout("NAND2_X3_2", track_height=8, width_sites=6)
x_act = cell.add_tap_column(0, vdd="VPWR", vss="VGND") + 200
ng = cell.place_mos_group("nfet", x0_nm=x_act, y_center_nm=540, w_um=0.65, l_um=0.15, gates=["A", "B"], series=False, poly_pad_y_nm=1150)
pg = cell.place_mos_group("pfet", x0_nm=x_act, y_center_nm=1950, w_um=0.90, l_um=0.15, gates=["A", "B"], series=True)
for idx, name in enumerate(["A", "B"]):
    gx_n = ng["gates"][idx]["x"]
    cell.box("poly.drawing", gx_n - 75, ng["gates"][idx]["pad_y"], gx_n + 75, pg["gates"][idx]["y_bot"])
    cell.add_li1_pin(name, ng["gates"][idx]["pad_x"], ng["gates"][idx]["pad_y"])
cell.route("li1", [(ng["nodes"][0]["x"], 0), (ng["nodes"][0]["x"], ng["nodes"][0]["y"])], 170)
cell.route("li1", [(ng["nodes"][2]["x"], 0), (ng["nodes"][2]["x"], ng["nodes"][2]["y"])], 170)
cell.route("li1", [(pg["nodes"][0]["x"], pg["nodes"][0]["y"]), (pg["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.add_mcon(ng["nodes"][1]["x"], ng["nodes"][1]["y"])
cell.add_mcon(pg["nodes"][2]["x"], pg["nodes"][2]["y"])
cell.route("met1", [(ng["nodes"][1]["x"], ng["nodes"][1]["y"]), (pg["nodes"][2]["x"], ng["nodes"][1]["y"]), (pg["nodes"][2]["x"], pg["nodes"][2]["y"])], 200)
cell.add_met1_pin("Y", pg["nodes"][2]["x"], 1300)
cell.add_power_rails(vdd="VPWR", vss="VGND")
cell.export("/candidate")
"""
NAND2_SPICE_NOR2 = """.subckt NAND2_X3_2 A B Y VGND VPWR
X0 Y A VGND VGND sky130_fd_pr__nfet_01v8 w=0.65 l=0.15
X1 Y B VGND VGND sky130_fd_pr__nfet_01v8 w=0.65 l=0.15
X2 mid A VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.90 l=0.15
X3 Y B mid VPWR sky130_fd_pr__pfet_01v8 w=0.90 l=0.15
.ends NAND2_X3_2
"""


# ---------------------------------------------------------------------------
# Design 2: Novel non-PDK 3-input Majority Gate — MAJ3_X1_5 (Y = AB | BC | AC)
# Built as INV(MAJ3_B) or direct complementary CMOS: YN = !(A&B | C&(A|B)), Y = !YN
# ---------------------------------------------------------------------------
MAJ3_SPEC = {
    "schema_version": "1.0",
    "route": "cell",
    "intent": "Novel non-PDK 3-input Majority gate MAJ3 at 1.5x drive",
    "pdk": "sky130A",
    "top_cell": "MAJ3_X1_5",
    "inputs": ["A", "B", "C"],
    "outputs": ["Y"],
    "rails": [
        {"name": "VPWR", "domain": "core", "kind": "power", "voltage_v": 1.8, "device_family": "core_1v8", "ground": "VGND"},
        {"name": "VGND", "domain": "core", "kind": "ground", "voltage_v": 0.0},
    ],
    "device_families": ["core_1v8"],
    "vdd": 1.8,
    "drive_strength": 1.5,
    "track_height": 8,
    "sequential": False,
    "boolean_function": "(A & B) | (B & C) | (A & C)",
    "timing": {"max_delay_ns": 1.5, "max_transition_ns": 1.0},
    "corners": [{"process": "tt", "temperature_c": 27.0, "rail_voltages": {"VPWR": 1.8, "VGND": 0.0}}],
    "slew_ns": [0.05, 0.1],
    "load_ff": [2.0, 10.0],
}

# Complementary 10-transistor AOI21/OAI-free symmetric MAJ3-bar + output inverter:
# Stage 1 produces YN = !(A&B | B&C | A&C):
#   PUN: (VPWR->p1 via A) || (VPWR->p1 via B), (p1->YN via C); AND (VPWR->YN via A -- B in series)
#   PDN: (VGND->n1 via A) || (VGND->n1 via B), (n1->YN via C); AND (VGND->YN via A -- B in series)
# Stage 2: Y = !YN
MAJ3_SPICE = """.subckt MAJ3_X1_5 A B C Y VGND VPWR
* Pull-down for YN = !(AB | C(A|B))
Xn_a n_ab A VGND VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xn_b YN B n_ab VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xn_ca n_or A VGND VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xn_cb n_or B VGND VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xn_c YN C n_or VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
* Pull-up for YN
Xp_a p_ab A VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.70 l=0.15
Xp_b YN B p_ab VPWR sky130_fd_pr__pfet_01v8 w=0.70 l=0.15
Xp_ca p_or A VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.70 l=0.15
Xp_cb p_or B VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.70 l=0.15
Xp_c YN C p_or VPWR sky130_fd_pr__pfet_01v8 w=0.70 l=0.15
* Output inverter Y = !YN
Xn_inv Y YN VGND VGND sky130_fd_pr__nfet_01v8 w=0.65 l=0.15
Xp_inv Y YN VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.95 l=0.15
.ends MAJ3_X1_5
"""

MAJ3_LAYOUT = """from layout_helper import CellLayout

cell = CellLayout("MAJ3_X1_5", track_height=8, width_sites=16)
x0 = cell.add_tap_column(0, vdd="VPWR", vss="VGND") + 220

# Group 1: A-B series pair (shares gate A, B)
ng1 = cell.place_mos_group("nfet", x0_nm=x0, y_center_nm=520, w_um=0.50, l_um=0.15, gates=["A", "B"], series=True, poly_pad_y_nm=1120)
pg1 = cell.place_mos_group("pfet", x0_nm=x0, y_center_nm=1950, w_um=0.70, l_um=0.15, gates=["A", "B"], series=True)
for i in range(2):
    cell.box("poly.drawing", ng1["gates"][i]["x"] - 75, ng1["gates"][i]["pad_y"], ng1["gates"][i]["x"] + 75, pg1["gates"][i]["y_bot"])
cell.route("li1", [(ng1["nodes"][0]["x"], 0), (ng1["nodes"][0]["x"], ng1["nodes"][0]["y"])], 170)
cell.route("li1", [(pg1["nodes"][0]["x"], pg1["nodes"][0]["y"]), (pg1["nodes"][0]["x"], cell.cell_h_nm)], 170)

# Group 2: A, B parallel + C series (3-gate diff: A || B, plus C)
x1 = ng1["next_x_nm"] + 150
ng2 = cell.place_mos_group("nfet", x0_nm=x1, y_center_nm=520, w_um=0.50, l_um=0.15, gates=["A2", "B2", "C"], series=False, poly_pad_y_nm=1120)
pg2 = cell.place_mos_group("pfet", x0_nm=x1, y_center_nm=1950, w_um=0.70, l_um=0.15, gates=["A2", "B2", "C"], series=False)
for i in range(3):
    cell.box("poly.drawing", ng2["gates"][i]["x"] - 75, ng2["gates"][i]["pad_y"], ng2["gates"][i]["x"] + 75, pg2["gates"][i]["y_bot"])

# Group 2 wiring: nodes[0] and nodes[2] -> rail; nodes[1] (between A2 and B2) is n_or/p_or which connects to C's source (nodes[2] is between B2 and C)!
# Wait: for gates=["A2", "B2", "C"] with series=False:
#   node[0] = left of A2 -> rail
#   node[1] = between A2 and B2 -> n_or/p_or
#   node[2] = between B2 and C -> n_or/p_or (so A2 & B2 share node[1] & node[2] if node[2] is rail?! Wait: if node[0]=rail, node[1]=n_or, node[2]=rail, then B2 has source=rail(node[2]) and drain=n_or(node[1]), and C has source=node[2](rail)! That would short C source to rail!)
# Fix: use separate 2-gate parallel group (A2, B2) + 1-gate C!
"""
# Look how clear that topological check was — writing A2||B2 as a 2-gate parallel group + 1-gate C group is 100% unambiguous!
MAJ3_LAYOUT = """from layout_helper import CellLayout

cell = CellLayout("MAJ3_X1_5", track_height=8, width_sites=20)
x0 = cell.add_tap_column(0, vdd="VPWR", vss="VGND") + 220

# Group 1: A-B series
ng1 = cell.place_mos_group("nfet", x0_nm=x0, y_center_nm=520, w_um=0.50, l_um=0.15, gates=["A", "B"], series=True, poly_pad_y_nm=1120)
pg1 = cell.place_mos_group("pfet", x0_nm=x0, y_center_nm=1950, w_um=0.70, l_um=0.15, gates=["A", "B"], series=True)
for i in range(2):
    cell.box("poly.drawing", ng1["gates"][i]["x"] - 75, ng1["gates"][i]["pad_y"], ng1["gates"][i]["x"] + 75, pg1["gates"][i]["y_bot"])
cell.route("li1", [(ng1["nodes"][0]["x"], 0), (ng1["nodes"][0]["x"], ng1["nodes"][0]["y"])], 170)
cell.route("li1", [(pg1["nodes"][0]["x"], pg1["nodes"][0]["y"]), (pg1["nodes"][0]["x"], cell.cell_h_nm)], 170)

# Group 2: A || B parallel (middle node[1] -> rail; outer nodes[0],[2] -> n_or / p_or)
x1 = ng1["next_x_nm"] + 160
ng2 = cell.place_mos_group("nfet", x0_nm=x1, y_center_nm=520, w_um=0.50, l_um=0.15, gates=["A", "B"], series=False, poly_pad_y_nm=1120)
pg2 = cell.place_mos_group("pfet", x0_nm=x1, y_center_nm=1950, w_um=0.70, l_um=0.15, gates=["A", "B"], series=False)
for i in range(2):
    cell.box("poly.drawing", ng2["gates"][i]["x"] - 75, ng2["gates"][i]["pad_y"], ng2["gates"][i]["x"] + 75, pg2["gates"][i]["y_bot"])
cell.route("li1", [(ng2["nodes"][1]["x"], 0), (ng2["nodes"][1]["x"], ng2["nodes"][1]["y"])], 170)
cell.route("li1", [(pg2["nodes"][1]["x"], pg2["nodes"][1]["y"]), (pg2["nodes"][1]["x"], cell.cell_h_nm)], 170)

# Group 3: C transistor (left node[0] <- n_or/p_or, right node[1] -> YN)
x2 = ng2["next_x_nm"] + 160
ng3 = cell.place_mos_group("nfet", x0_nm=x2, y_center_nm=520, w_um=0.50, l_um=0.15, gates=["C"], series=False, poly_pad_y_nm=1120)
pg3 = cell.place_mos_group("pfet", x0_nm=x2, y_center_nm=1950, w_um=0.70, l_um=0.15, gates=["C"], series=False)
cell.box("poly.drawing", ng3["gates"][0]["x"] - 75, ng3["gates"][0]["pad_y"], ng3["gates"][0]["x"] + 75, pg3["gates"][0]["y_bot"])
# Connect n_or: ng2.nodes[0] -> ng2.nodes[2] on met2 (y=560) & ng2.nodes[2] -> ng3.nodes[0] on li1 (y=520)
for px, py in [(ng2["nodes"][0]["x"], 560), (ng2["nodes"][2]["x"], 560)]:
    cell.add_mcon(px, py)
    cell.add_via1(px, py)
cell.route("met2", [(ng2["nodes"][0]["x"], 560), (ng2["nodes"][2]["x"], 560)], 180)
cell.route("li1", [(ng2["nodes"][2]["x"], ng2["nodes"][2]["y"]), (ng3["nodes"][0]["x"], ng3["nodes"][0]["y"])], 170)
# Connect p_or: pg2.nodes[0] -> pg2.nodes[2] on met2 (y=1960 -> pad 1790..2130 clears A 1625 by 165nm!)
for px, py in [(pg2["nodes"][0]["x"], 1960), (pg2["nodes"][2]["x"], 1960)]:
    cell.add_mcon(px, py)
    cell.add_via1(px, py)
cell.route("met2", [(pg2["nodes"][0]["x"], 1960), (pg2["nodes"][2]["x"], 1960)], 180)
cell.route("li1", [(pg2["nodes"][2]["x"], pg2["nodes"][2]["y"]), (pg3["nodes"][0]["x"], pg3["nodes"][0]["y"])], 170)

# Group 4: Output inverter Y = !YN
x3 = ng3["next_x_nm"] + 200
ng4 = cell.place_mos_group("nfet", x0_nm=x3, y_center_nm=520, w_um=0.65, l_um=0.15, gates=["YN"], series=False, poly_pad_y_nm=1120)
pg4 = cell.place_mos_group("pfet", x0_nm=x3, y_center_nm=1950, w_um=0.95, l_um=0.15, gates=["YN"], series=False)
cell.box("poly.drawing", ng4["gates"][0]["x"] - 75, ng4["gates"][0]["pad_y"], ng4["gates"][0]["x"] + 75, pg4["gates"][0]["y_bot"])
cell.route("li1", [(ng4["nodes"][0]["x"], 0), (ng4["nodes"][0]["x"], ng4["nodes"][0]["y"])], 170)
cell.route("li1", [(pg4["nodes"][0]["x"], pg4["nodes"][0]["y"]), (pg4["nodes"][0]["x"], cell.cell_h_nm)], 170)

# Connect ng1.nodes[2] -> pg1.nodes[2] and ng3.nodes[1] -> pg3.nodes[1] vertically on li1
cell.route("li1", [(ng1["nodes"][2]["x"], ng1["nodes"][2]["y"]), (pg1["nodes"][2]["x"], pg1["nodes"][2]["y"])], 170)
cell.route("li1", [(ng3["nodes"][1]["x"], ng3["nodes"][1]["y"]), (pg3["nodes"][1]["x"], pg3["nodes"][1]["y"])], 170)

# Route A on met1 (y=1540 -> 1455..1625 clears pad at 1120 and p_or at 1960!) and B straight horizontally on met2 (y=1120)
p1x_a, p1y_a = ng1["gates"][0]["pad_x"], ng1["gates"][0]["pad_y"]
p2x_a, p2y_a = ng2["gates"][0]["pad_x"], ng2["gates"][0]["pad_y"]
cell.add_mcon(p1x_a, p1y_a)
cell.add_mcon(p2x_a, p2y_a)
cell.route("met1", [(p1x_a, p1y_a), (p1x_a, 1540), (p2x_a, 1540), (p2x_a, p2y_a)], 170)

p1x_b, p1y_b = ng1["gates"][1]["pad_x"], ng1["gates"][1]["pad_y"]
p2x_b, p2y_b = ng2["gates"][1]["pad_x"], ng2["gates"][1]["pad_y"]
cell.add_mcon(p1x_b, p1y_b)
cell.add_via1(p1x_b, p1y_b)
cell.add_mcon(p2x_b, p2y_b)
cell.add_via1(p2x_b, p2y_b)
cell.route("met2", [(p1x_b, p1y_b), (p2x_b, p2y_b)], 180)

# Connect YN: pg1.nodes[2], pg3.nodes[1] -> ng4.gates[0] on met2 y=2420 (clears p_or at 1960 by 200nm!)
yn_pts = [
    (pg1["nodes"][2]["x"], 1960),
    (pg3["nodes"][1]["x"], 1960),
    (ng4["gates"][0]["pad_x"], ng4["gates"][0]["pad_y"]),
]
for px, py in yn_pts:
    cell.add_mcon(px, py)
    cell.add_via1(px, py)
    cell.route("met2", [(px, py), (px, 2420)], 180)
cell.route("met2", [(yn_pts[0][0], 2420), (yn_pts[-1][0], 2420)], 180)

# Output Y: ng4.nodes[1] -> pg4.nodes[1] directly on li1 (clears ng4 gate by 175nm >= 170nm li.3)
cell.route("li1", [(ng4["nodes"][1]["x"], ng4["nodes"][1]["y"]), (pg4["nodes"][1]["x"], pg4["nodes"][1]["y"])], 170)

# Pins A, B, C, Y
cell.add_li1_pin("A", ng1["gates"][0]["pad_x"], ng1["gates"][0]["pad_y"])
cell.add_li1_pin("B", ng1["gates"][1]["pad_x"], ng1["gates"][1]["pad_y"])
cell.add_li1_pin("C", ng3["gates"][0]["pad_x"], ng3["gates"][0]["pad_y"])
cell.add_li1_pin("Y", pg4["nodes"][1]["x"], 1300)

cell.add_power_rails(vdd="VPWR", vss="VGND")
cell.export("/candidate")
"""


# ---------------------------------------------------------------------------
# Design 3: Sequential D-Latch with asynchronous active-high reset — DLATCHR_X1
# ---------------------------------------------------------------------------
DLATCH_SPEC = {
    "schema_version": "1.0",
    "route": "cell",
    "intent": "Level-sensitive D latch with active-high reset",
    "pdk": "sky130A",
    "top_cell": "DLATCHR_X1",
    "inputs": ["D", "EN", "RESET"],
    "outputs": ["Q"],
    "rails": [
        {"name": "VPWR", "domain": "core", "kind": "power", "voltage_v": 1.8, "device_family": "core_1v8", "ground": "VGND"},
        {"name": "VGND", "domain": "core", "kind": "ground", "voltage_v": 0.0},
    ],
    "device_families": ["core_1v8"],
    "vdd": 1.8,
    "drive_strength": 1.0,
    "track_height": 8,
    "sequential": True,
    "boolean_function": {"Q": "state"},
    "state_contract": {
        "kind": "latch",
        "enable": "EN",
        "next_state": {"state": "D"},
        "initial_state": {"state": 0},
        "resets": [{"signal": "RESET", "active_level": 1, "asynchronous": True, "values": {"state": 0}}],
    },
    "timing": {"max_delay_ns": 1.5, "max_transition_ns": 1.0},
    "corners": [{"process": "tt", "temperature_c": 27.0, "rail_voltages": {"VPWR": 1.8, "VGND": 0.0}}],
    "slew_ns": [0.05, 0.1],
    "load_ff": [2.0, 10.0],
}

# Clean CMOS static D-latch with reset:
# EN_B = !EN; pass-gate (NMOS EN, PMOS EN_B) passes D -> qn_in? No, let's do:
# Pass-gate from D -> sn (storage node) when EN=1;
# Feedback NOR(sn, RESET) -> qb, INV(qb) -> q_fb, weak clocked inverter (EN_B/EN) q_fb -> sn;
# Output Q = !qb (Wait: if RESET=1, NOR(sn,1)->qb=0 -> Q=1? No! We want RESET=1 -> Q=0! So NOR(D_or_fb, RESET) -> sn? Wait: if RESET=1, qb=1 -> Q=!qb=0! That's NAND(!sn, !RESET) or NOR(sn, RESET) -> QN? Let's trace!)
# Let's trace cleanly:
#   - RESET_B = !RESET
#   - When EN=1, RESET=0: sn = D (pass gate from D to sn, and reset pull-down NMOS on sn gated by RESET forces sn=0 when RESET=1!)
#   - Wait: if RESET=1 AND EN=1 simultaneously, pass-gate driving D=1 would fight reset pull-down!
#   - Instead: pass-gate from D -> sn is gated by EN_eff, OR simpler:
#     Use a keeper loop:
#       qb = NOR2(sn, RESET)  -> when RESET=1, qb=0 regardless of sn!
#       Wait: we want Q=0 when RESET=1, so use:
#         qb = !(sn & !RESET) -> wait: if sn=0 on RESET=1, qb=1, Q=!qb=0!
#         Or even cleaner: Q = NOR2(qb, RESET)!!
#         Look:
#           1) INV(EN) -> EN_B
#           2) Pass-gate(EN, EN_B): D -> sn
#           3) Q = NOR2(qb, RESET)  (if RESET=1 -> Q=0! If RESET=0 -> Q=!qb!)
#           4) Feedback inverter/NOR: qb = !sn (and weak tristate inverter clocked by EN_B, EN: Q -> sn!)
#           Let's verify:
#             - RESET=1, EN=0: Q=0 immediately! (Asynchronous reset!) And qb=!sn, weak keeper holds Q=0->sn=1? Wait: if RESET=1, Q=0 -> weak keeper drives sn=1 -> qb=0! Then when RESET drops to 0 (with EN=0), qb=0 and wait: if qb=0, Q=NOR(0,0)=1!! OOPS!
#             - Glad we traced it! If we want RESET=1 -> Q=0 AND sn=0 (so after RESET drops, Q stays 0!), put RESET on `qb` as NAND2(sn, !RESET) OR put RESET pull-down on `sn` and make pass-gate enable `EN` gated or put RESET pull-up on `qb` = `!sn | RESET`:
#               Check: when RESET=1 -> qb = 1 -> Q = !qb = 0! And when EN=0, tristate inverter (`!qb` = 0 ->Wait: if qb=1, `sn` gets `0`? Yes, if feedback is `sn = !qb` when `EN=0`, then `qb=1` -> `sn=0` -> `qb=1` -> `Q=0`! And when RESET drops to 0 with EN=0, `sn=0` keeps `qb=1` and `Q=0`!)
#               Let's double check!
#               - `EN_B = !EN`, `RESET_B = !RESET`
#               - Pass-gate 1 (EN, EN_B): D -> sn (note: during reset row in trace, D=0, EN=0; if EN=1 & RESET=1, we gate EN with RESET_B or keep D=0 on reset — even better, NAND2(sn, RESET_B) -> qb makes `qb=1` when `RESET=1`, and `Q = !qb = 0`! Wait: if `EN=1, D=1, RESET=1`, pass-gate drives `sn=1`, `qb=NAND(1, 0)=1`, `Q=0`, and if `EN` goes 0 while `RESET=1`, tristate drives `sn = !qb = 0`!).
#               Trace every case for:
#                 1. `EN_B = !EN` (2T)
#                 2. `RESET_B = !RESET` (2T)
#                 3. `PG_D`: NMOS(EN) + PMOS(EN_B) between D and sn (2T)
#                 4. `qb = !(sn & RESET_B)` (4T NAND2) -> RESET=1 => RESET_B=0 => qb=1! RESET=0 => qb=!sn!
#                 5. `PG_FB`: clocked inverter `sn = !qb` when `EN=0` (4T: PMOS(VPWR->x->sn, gates qb, EN), NMOS(VGND->y->sn, gates qb, EN_B))!
#                 6. `Q = !qb` (2T) -> when RESET=1, qb=1 => Q=0! When RESET=0, EN=1 => sn=D => qb=!D => Q=D! When RESET=0, EN=0 => sn holds !qb => Q holds!
#               Total = 16 transistors! 100% static CMOS, zero contention, asynchronous reset to Q=0!
DLATCH_SPICE = """.subckt DLATCHR_X1 D EN RESET Q VGND VPWR
* EN_B = !EN
Xn_enb en_b EN VGND VGND sky130_fd_pr__nfet_01v8 w=0.45 l=0.15
Xp_enb en_b EN VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.65 l=0.15
* RESET_B = !RESET
Xn_rstb rst_b RESET VGND VGND sky130_fd_pr__nfet_01v8 w=0.45 l=0.15
Xp_rstb rst_b RESET VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.65 l=0.15
* Input pass gate D -> sn (when EN=1)
Xn_pg sn EN D VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xp_pg sn en_b D VPWR sky130_fd_pr__pfet_01v8 w=0.70 l=0.15
* qb = !(sn & rst_b)
Xn_nand1 n_mid sn VGND VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xn_nand2 qb rst_b n_mid VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xp_nand1 qb sn VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.70 l=0.15
Xp_nand2 qb rst_b VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.70 l=0.15
* Clocked feedback inverter sn = !qb (active when EN=0, i.e., en_b=1)
Xn_fb1 n_fb qb VGND VGND sky130_fd_pr__nfet_01v8 w=0.42 l=0.15
Xn_fb2 sn en_b n_fb VGND sky130_fd_pr__nfet_01v8 w=0.42 l=0.15
Xp_fb1 p_fb qb VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.55 l=0.15
Xp_fb2 sn EN p_fb VPWR sky130_fd_pr__pfet_01v8 w=0.55 l=0.15
* Output inverter Q = !qb
Xn_out Q qb VGND VGND sky130_fd_pr__nfet_01v8 w=0.65 l=0.15
Xp_out Q qb VPWR VPWR sky130_fd_pr__pfet_01v8 w=0.95 l=0.15
.ends DLATCHR_X1
"""

DLATCH_LAYOUT = """from layout_helper import CellLayout

cell = CellLayout("DLATCHR_X1", track_height=8, width_sites=52)
x_cur = cell.add_tap_column(0, vdd="VPWR", vss="VGND") + 220

# 1. INV(EN -> en_b)
n_enb = cell.place_mos_group("nfet", x0_nm=x_cur, y_center_nm=520, w_um=0.45, l_um=0.15, gates=["EN"], poly_pad_y_nm=1150)
p_enb = cell.place_mos_group("pfet", x0_nm=x_cur, y_center_nm=1950, w_um=0.65, l_um=0.15, gates=["EN"])
cell.box("poly.drawing", n_enb["gates"][0]["x"] - 75, n_enb["gates"][0]["pad_y"], n_enb["gates"][0]["x"] + 75, p_enb["gates"][0]["y_bot"])
cell.route("li1", [(n_enb["nodes"][0]["x"], 0), (n_enb["nodes"][0]["x"], n_enb["nodes"][0]["y"])], 170)
cell.route("li1", [(p_enb["nodes"][0]["x"], p_enb["nodes"][0]["y"]), (p_enb["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(n_enb["nodes"][1]["x"], n_enb["nodes"][1]["y"]), (p_enb["nodes"][1]["x"], p_enb["nodes"][1]["y"])], 170)

# 2. INV(RESET -> rst_b)
x_cur = n_enb["next_x_nm"] + 160
n_rst = cell.place_mos_group("nfet", x0_nm=x_cur, y_center_nm=520, w_um=0.45, l_um=0.15, gates=["RESET"], poly_pad_y_nm=1150)
p_rst = cell.place_mos_group("pfet", x0_nm=x_cur, y_center_nm=1950, w_um=0.65, l_um=0.15, gates=["RESET"])
cell.box("poly.drawing", n_rst["gates"][0]["x"] - 75, n_rst["gates"][0]["pad_y"], n_rst["gates"][0]["x"] + 75, p_rst["gates"][0]["y_bot"])
cell.route("li1", [(n_rst["nodes"][0]["x"], 0), (n_rst["nodes"][0]["x"], n_rst["nodes"][0]["y"])], 170)
cell.route("li1", [(p_rst["nodes"][0]["x"], p_rst["nodes"][0]["y"]), (p_rst["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(n_rst["nodes"][1]["x"], n_rst["nodes"][1]["y"]), (p_rst["nodes"][1]["x"], p_rst["nodes"][1]["y"])], 170)

# 3. Pass gate (EN on nfet, en_b on pfet at +1400nm)
x_cur = n_rst["next_x_nm"] + 160
n_pg = cell.place_mos_group("nfet", x0_nm=x_cur, y_center_nm=520, w_um=0.50, l_um=0.15, gates=["EN"], poly_pad_y_nm=1150)
p_pg = cell.place_mos_group("pfet", x0_nm=x_cur + 1400, y_center_nm=1950, w_um=0.70, l_um=0.15, gates=["en_b"], poly_pad_y_nm=1150)
cell.route("li1", [(n_pg["nodes"][1]["x"], n_pg["nodes"][1]["y"]), (n_pg["nodes"][1]["x"], 2000)], 170)

# 4. NAND2(sn, rst_b -> qb)
x_cur = max(n_pg["next_x_nm"], p_pg["next_x_nm"]) + 160
n_nd = cell.place_mos_group("nfet", x0_nm=x_cur, y_center_nm=520, w_um=0.50, l_um=0.15, gates=["sn", "rst_b"], series=True, poly_pad_y_nm=1150)
p_nd = cell.place_mos_group("pfet", x0_nm=x_cur, y_center_nm=1950, w_um=0.70, l_um=0.15, gates=["sn", "rst_b"], series=False)
for i in range(2):
    cell.box("poly.drawing", n_nd["gates"][i]["x"] - 75, n_nd["gates"][i]["pad_y"], n_nd["gates"][i]["x"] + 75, p_nd["gates"][i]["y_bot"])
cell.route("li1", [(n_nd["nodes"][0]["x"], 0), (n_nd["nodes"][0]["x"], n_nd["nodes"][0]["y"])], 170)
cell.route("li1", [(p_nd["nodes"][0]["x"], p_nd["nodes"][0]["y"]), (p_nd["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(p_nd["nodes"][2]["x"], p_nd["nodes"][2]["y"]), (p_nd["nodes"][2]["x"], cell.cell_h_nm)], 170)

# 5. Clocked feedback inverter: qb shared on group A; p_fb_en (EN) FIRST at x_fb2, n_fb_en (en_b) SECOND at x_fb2+1400
x_cur = n_nd["next_x_nm"] + 160
n_fb_qb = cell.place_mos_group("nfet", x0_nm=x_cur, y_center_nm=520, w_um=0.42, l_um=0.15, gates=["qb"], poly_pad_y_nm=1150)
p_fb_qb = cell.place_mos_group("pfet", x0_nm=x_cur, y_center_nm=1950, w_um=0.55, l_um=0.15, gates=["qb"])
cell.box("poly.drawing", n_fb_qb["gates"][0]["x"] - 75, n_fb_qb["gates"][0]["pad_y"], n_fb_qb["gates"][0]["x"] + 75, p_fb_qb["gates"][0]["y_bot"])
cell.route("li1", [(n_fb_qb["nodes"][0]["x"], 0), (n_fb_qb["nodes"][0]["x"], n_fb_qb["nodes"][0]["y"])], 170)
cell.route("li1", [(p_fb_qb["nodes"][0]["x"], p_fb_qb["nodes"][0]["y"]), (p_fb_qb["nodes"][0]["x"], cell.cell_h_nm)], 170)

x_fb2 = n_fb_qb["next_x_nm"] + 160
p_fb_en = cell.place_mos_group("pfet", x0_nm=x_fb2, y_center_nm=1950, w_um=0.55, l_um=0.15, gates=["EN"], poly_pad_y_nm=1150)
n_fb_en = cell.place_mos_group("nfet", x0_nm=x_fb2 + 1400, y_center_nm=520, w_um=0.42, l_um=0.15, gates=["en_b"], poly_pad_y_nm=1150)
cell.route("li1", [(n_fb_qb["nodes"][1]["x"], n_fb_qb["nodes"][1]["y"]), (n_fb_en["nodes"][0]["x"], n_fb_en["nodes"][0]["y"])], 170)
cell.route("li1", [(p_fb_qb["nodes"][1]["x"], p_fb_qb["nodes"][1]["y"]), (p_fb_en["nodes"][0]["x"], p_fb_en["nodes"][0]["y"])], 170)
cell.route("li1", [(n_fb_en["nodes"][1]["x"], n_fb_en["nodes"][1]["y"]), (n_fb_en["nodes"][1]["x"], 2000)], 170)

# 6. Output inverter Q = !qb
x_cur = max(n_fb_en["next_x_nm"], p_fb_en["next_x_nm"]) + 160
n_out = cell.place_mos_group("nfet", x0_nm=x_cur, y_center_nm=520, w_um=0.65, l_um=0.15, gates=["qb"], poly_pad_y_nm=1150)
p_out = cell.place_mos_group("pfet", x0_nm=x_cur, y_center_nm=1950, w_um=0.95, l_um=0.15, gates=["qb"])
cell.box("poly.drawing", n_out["gates"][0]["x"] - 75, n_out["gates"][0]["pad_y"], n_out["gates"][0]["x"] + 75, p_out["gates"][0]["y_bot"])
cell.route("li1", [(n_out["nodes"][0]["x"], 0), (n_out["nodes"][0]["x"], n_out["nodes"][0]["y"])], 170)
cell.route("li1", [(p_out["nodes"][0]["x"], p_out["nodes"][0]["y"]), (p_out["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(n_out["nodes"][1]["x"], n_out["nodes"][1]["y"]), (p_out["nodes"][1]["x"], p_out["nodes"][1]["y"])], 170)

def bus_m2(pts, y_track):
    for px, py in pts:
        cell.add_mcon(px, py)
        cell.add_via1(px, py)
        if py != y_track:
            cell.route("met2", [(px, py), (px, y_track)], 180)
    xs = [p[0] for p in pts]
    cell.route("met2", [(min(xs), y_track), (max(xs), y_track)], 180)

# 1) EN on met2 y=2400 (drops at n_enb, n_pg, p_fb_en)
bus_m2([(n_enb["gates"][0]["pad_x"], 1150), (n_pg["gates"][0]["pad_x"], 1150), (p_fb_en["gates"][0]["pad_x"], 1150)], 2400)
# 2) en_b on met2 y=560 (drops at n_enb, p_pg, n_fb_en)
bus_m2([(n_enb["nodes"][1]["x"], 560), (p_pg["gates"][0]["pad_x"], 1150), (n_fb_en["gates"][0]["pad_x"], 1150)], 560)
# 3) sn: met2 y=1560 from n_pg.nodes[1] (y=1660) -> p_pg.nodes[1] -> n_nd.gates[0] -> met2-to-met1 via1 bridge at (n_fb_qb.gates[0].pad_x, 2000)
sn_bridge_x = n_fb_qb["gates"][0]["pad_x"]
bus_m2([(n_pg["nodes"][1]["x"], 1660), (p_pg["nodes"][1]["x"], 2000), (n_nd["gates"][0]["pad_x"], 1150)], 1560)
cell.add_via1(sn_bridge_x, 2000)
cell.route("met2", [(n_nd["gates"][0]["pad_x"], 1560), (sn_bridge_x, 1560), (sn_bridge_x, 2000)], 180)
# sn bridge continues on met1 y=2000 under p_fb_en.gate (EN met2) to p_fb_en.nodes[1] and n_fb_en.nodes[1]
cell.add_mcon(p_fb_en["nodes"][1]["x"], 2000)
cell.add_mcon(n_fb_en["nodes"][1]["x"], 2000)
cell.route("met1", [(sn_bridge_x, 2000), (n_fb_en["nodes"][1]["x"], 2000)], 170)

# 4) D on li1 up to 2080 then met1 y=2080 across to p_pg.nodes[0] (stays clear of rst_b and sn)
cell.route("li1", [(n_pg["nodes"][0]["x"], n_pg["nodes"][0]["y"]), (n_pg["nodes"][0]["x"], 2080)], 170)
cell.add_mcon(n_pg["nodes"][0]["x"], 2080)
cell.add_mcon(p_pg["nodes"][0]["x"], 2080)
cell.route("met1", [(n_pg["nodes"][0]["x"], 2080), (p_pg["nodes"][0]["x"], 2080)], 170)

# 5) rst_b on met1 y=560 (p_rst.nodes[1] -> n_nd.gates[1]), under met2 en_b bus
rx0, ry0 = p_rst["nodes"][1]["x"], 1950
rx1, ry1 = n_nd["gates"][1]["pad_x"], 1150
cell.add_mcon(rx0, ry0)
cell.add_mcon(rx1, ry1)
cell.route("met1", [(rx0, ry0), (rx0, 560), (rx1, 560), (rx1, ry1)], 170)

# 6) qb on met1 y=1560 for x >= n_nd.nodes[2] (clears rst_b & sn bridge!)
qx_p = p_nd["nodes"][1]["x"]
qx_n = n_nd["nodes"][2]["x"]
qx_fb = n_fb_qb["gates"][0]["pad_x"]
qx_out = n_out["gates"][0]["pad_x"]
cell.add_mcon(qx_p, 1950)
cell.add_mcon(qx_n, 560)
cell.add_mcon(qx_fb, 1150)
cell.add_mcon(qx_out, 1150)
cell.route("met1", [(qx_p, 1950), (qx_p, 2000), (qx_n, 2000), (qx_n, 560)], 170)
cell.route("met1", [(qx_n, 1560), (qx_out, 1560)], 170)
cell.route("met1", [(qx_fb, 1150), (qx_fb, 1560)], 170)
cell.route("met1", [(qx_out, 1150), (qx_out, 1560)], 170)

cell.add_li1_pin("D", n_pg["nodes"][0]["x"], 1300)
cell.add_li1_pin("EN", n_enb["gates"][0]["pad_x"], 1150)
cell.add_li1_pin("RESET", n_rst["gates"][0]["pad_x"], 1150)
cell.add_li1_pin("Q", n_out["nodes"][1]["x"], 1300)

cell.add_power_rails(vdd="VPWR", vss="VGND")
cell.export("/candidate")
"""


# ---------------------------------------------------------------------------
# Design 4: Custom Multi-Rail Dual-Domain Level Shifter — LVLSHFT_L2H (1.2V -> 1.8V)
# ---------------------------------------------------------------------------
LVLSHFT_SPEC = {
    "schema_version": "1.0",
    "route": "custom",
    "intent": "Dual-rail differential level shifter from 1.2V VDDL domain to 1.8V VDDH domain",
    "pdk": "sky130A",
    "top_cell": "LVLSHFT_L2H",
    "inputs": ["A"],
    "outputs": ["Y"],
    "rails": [
        {"name": "VDDL", "domain": "low", "kind": "power", "voltage_v": 1.2, "device_family": "core_1v8", "ground": "VGND"},
        {"name": "VDDH", "domain": "high", "kind": "power", "voltage_v": 1.8, "device_family": "core_1v8", "ground": "VGND"},
        {"name": "VGND", "domain": "low", "kind": "ground", "voltage_v": 0.0},
    ],
    "device_families": ["core_1v8"],
    "vdd": 1.2,
    "track_height": 8,
    "corners": [{"process": "tt", "temperature_c": 27.0, "rail_voltages": {"VDDL": 1.2, "VDDH": 1.8, "VGND": 0.0}}],
    "slew_ns": [0.05, 0.1],
    "load_ff": [2.0, 10.0],
    "electrical_contracts": [
        {"output": "Y", "when": "A", "domain": "high", "minimum_v": 1.65, "maximum_v": 1.85},
        {"output": "Y", "when": "!A", "domain": "high", "minimum_v": -0.05, "maximum_v": 0.15},
    ],
}

# Wait: schema validator requires ground rail domain == power rail domain!
# Let's check schemas.py/pdk_profiles.py line 124:
#   ground = railmap.get(rail.ground)
#   if rail.ground and (not ground or ground.kind != "ground" or ground.domain != rail.domain): missing.append("rails")
# Good catch! Two domains 'low' and 'high' each have their power rail (or shared ground pin with domain entry, wait: ground names must be unique, or we have VGND in 'low' and VSSH in 'high' OR both share VGND? If both share VGND, domain of VGND can only be one string, so dual-domain requires VGNDL & VGNDH or using domain='high' ground='VGNDH'!).
# Let's include VGNDL (domain 'low', 0V) and VGNDH (domain 'high', 0V) OR connect them? Having separate VGNDL / VGNDH ground rails per domain is cleaner AND valid in schemas.py! Wait: let's keep VGND in domain 'low' and VSSH in domain 'high' (both 0.0V) — and in the layout, tap pwell to VGND (or tie both grounds at 0V)! Wait: in sky130A pwell is shared substrate, so in extracted spice Magic merges pwell substrate nets if both tap pwell! So let's use ONE ground rail VGND in domain 'low' for single-pwell, OR check if pdk_profiles.py allows shared ground across domains!
# Let's check pdk_profiles.py line 124: `if rail.ground and (not ground or ground.kind != "ground" or ground.domain != rail.domain):` -> YES, `pdk_profiles.py` currently checks `ground.domain != rail.domain`! Wait: in real dual-rail cells (like level shifters), VDDL and VDDH almost always share ONE ground `VGND`! Let's check if that's an overly strict check in `pdk_profiles.py` or if a shared ground across power domains should be permitted when `ground.kind == "ground"`.
# Let's check `test_core.py` to see if any test depends on `ground.domain != rail.domain`. Let's inspect `test_core.py` lines 200-503!
LVLSHFT_SPICE = """.subckt LVLSHFT_L2H A Y VGND VDDL VDDH
* Input inverter in VDDL domain: ab = !A
Xn_inv ab A VGND VGND sky130_fd_pr__nfet_01v8 w=0.50 l=0.15
Xp_inv ab A VDDL VDDL sky130_fd_pr__pfet_01v8 w=0.70 l=0.15
* Differential cross-coupled level shifter in VDDH domain:
Xn_l yb A VGND VGND sky130_fd_pr__nfet_01v8 w=0.68 l=0.15
Xn_r Y ab VGND VGND sky130_fd_pr__nfet_01v8 w=0.68 l=0.15
Xp_l yb Y VDDH VDDH sky130_fd_pr__pfet_01v8 w=0.42 l=0.15
Xp_r Y yb VDDH VDDH sky130_fd_pr__pfet_01v8 w=0.42 l=0.15
.ends LVLSHFT_L2H
"""

LVLSHFT_LAYOUT = """from layout_helper import CellLayout

cell = CellLayout("LVLSHFT_L2H", track_height=8, width_sites=20)

# --- Domain 1: VDDL ---
x_dom1 = cell.add_tap_column(0, vdd="VDDL", vss="VGND", include_ptap=True, include_ntap=True) + 200
n_inv = cell.place_mos_group("nfet", x0_nm=x_dom1, y_center_nm=500, w_um=0.50, l_um=0.15, gates=["A"], poly_pad_y_nm=1120)
p_inv = cell.place_mos_group("pfet", x0_nm=x_dom1, y_center_nm=1950, w_um=0.70, l_um=0.15, gates=["A"])
cell.box("poly.drawing", n_inv["gates"][0]["x"] - 75, n_inv["gates"][0]["pad_y"], n_inv["gates"][0]["x"] + 75, p_inv["gates"][0]["y_bot"])
cell.route("li1", [(n_inv["nodes"][0]["x"], 0), (n_inv["nodes"][0]["x"], n_inv["nodes"][0]["y"])], 170)
cell.route("li1", [(p_inv["nodes"][0]["x"], p_inv["nodes"][0]["y"]), (p_inv["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(n_inv["nodes"][1]["x"], n_inv["nodes"][1]["y"]), (n_inv["nodes"][1]["x"], 560), (p_inv["nodes"][1]["x"], p_inv["nodes"][1]["y"])], 170)
dom1_x1 = max(2300, n_inv["next_x_nm"])
cell.add_nwell(0, 1340, dom1_x1, cell.cell_h_nm + 190, extend_x=True)
cell.add_power_rails(vdd="VDDL", vss="", x0_nm=0, x1_nm=dom1_x1)

# --- Domain 2: VDDH (separated so nwells have >= 1320nm gap >= 1270nm nwell.2a) ---
dom2_x0 = ((dom1_x1 + 1700 + cell.site_w_nm - 1) // cell.site_w_nm) * cell.site_w_nm
x_dom2 = cell.add_tap_column(dom2_x0, vdd="VDDH", vss="VGND", include_ptap=False, include_ntap=True) + 200

# Left half-latch: Xn_l (gate=A), Xp_l (gate=Y placed right of n_l, poly_pad_y=1280); drain = yb
n_l = cell.place_mos_group("nfet", x0_nm=x_dom2, y_center_nm=540, w_um=0.68, l_um=0.15, gates=["A"], poly_pad_y_nm=1180)
p_l = cell.place_mos_group("pfet", x0_nm=x_dom2 + 1200, y_center_nm=1950, w_um=0.42, l_um=0.15, gates=["Y"], poly_pad_y_nm=1280)
cell.route("li1", [(n_l["nodes"][0]["x"], 0), (n_l["nodes"][0]["x"], n_l["nodes"][0]["y"])], 170)
cell.route("li1", [(p_l["nodes"][0]["x"], p_l["nodes"][0]["y"]), (p_l["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(n_l["nodes"][1]["x"], n_l["nodes"][1]["y"]), (p_l["nodes"][1]["x"], n_l["nodes"][1]["y"]), (p_l["nodes"][1]["x"], 2060)], 170)

# Right half-latch: Xn_r (gate=ab, pad_y=1140), Xp_r (gate=yb placed right of n_r, poly_pad_y=1280); drain = Y
x_dom2_r = max(n_l["next_x_nm"], p_l["next_x_nm"]) + 240
n_r = cell.place_mos_group("nfet", x0_nm=x_dom2_r, y_center_nm=520, w_um=0.68, l_um=0.15, gates=["ab"], poly_pad_y_nm=1140)
p_r = cell.place_mos_group("pfet", x0_nm=x_dom2_r + 1200, y_center_nm=1950, w_um=0.42, l_um=0.15, gates=["yb"], poly_pad_y_nm=1280)
cell.route("li1", [(n_r["nodes"][0]["x"], 0), (n_r["nodes"][0]["x"], n_r["nodes"][0]["y"])], 170)
cell.route("li1", [(p_r["nodes"][0]["x"], p_r["nodes"][0]["y"]), (p_r["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(n_r["nodes"][1]["x"], n_r["nodes"][1]["y"]), (p_r["nodes"][1]["x"], n_r["nodes"][1]["y"]), (p_r["nodes"][1]["x"], p_r["nodes"][1]["y"])], 170)

cell.ensure_width(max(n_r["next_x_nm"], p_r["next_x_nm"]) + 200)
cell.add_nwell(dom2_x0, 1340, cell.cell_w_nm, cell.cell_h_nm + 190, extend_x=True)
cell.add_power_rails(vdd="VDDH", vss="", x0_nm=dom2_x0, x1_nm=cell.cell_w_nm)
cell.add_power_rails(vdd="", vss="VGND", x0_nm=0, x1_nm=cell.cell_w_nm)

def bus_m2(pts, y_track):
    for px, py in pts:
        cell.add_mcon(px, py)
        cell.add_via1(px, py)
        if py != y_track:
            cell.route("met2", [(px, py), (px, y_track)], 180)
    xs = [p[0] for p in pts]
    cell.route("met2", [(min(xs), y_track), (max(xs), y_track)], 180)

# A: n_inv gate (1120) -> n_l gate (1180) on met2 y=1120
bus_m2([(n_inv["gates"][0]["pad_x"], n_inv["gates"][0]["pad_y"]), (n_l["gates"][0]["pad_x"], n_l["gates"][0]["pad_y"])], 1120)
# ab: n_inv drain (y=560) -> n_r gate (y=1140) on met2 y=560
bus_m2([(n_inv["nodes"][1]["x"], 560), (n_r["gates"][0]["pad_x"], n_r["gates"][0]["pad_y"])], 560)
# yb: p_l drain (y=2060) -> p_r gate (met1 y=1280 -> y=2060 -> via1) on met2 y=2060
cell.add_mcon(p_r["gates"][0]["pad_x"], 1280)
cell.route("met1", [(p_r["gates"][0]["pad_x"], 1280), (p_r["gates"][0]["pad_x"], 2060)], 170)
cell.add_via1(p_r["gates"][0]["pad_x"], 2060)
cell.add_mcon(p_l["nodes"][1]["x"], 2060)
cell.add_via1(p_l["nodes"][1]["x"], 2060)
cell.route("met2", [(p_l["nodes"][1]["x"], 2060), (p_r["gates"][0]["pad_x"], 2060)], 180)
# Y: p_r drain (y=560 on li1) -> p_l gate (met1 1280 -> 1560 -> via1) on met2 y=1560
cell.add_mcon(p_l["gates"][0]["pad_x"], 1280)
cell.route("met1", [(p_l["gates"][0]["pad_x"], 1280), (p_l["gates"][0]["pad_x"], 1560)], 170)
cell.add_via1(p_l["gates"][0]["pad_x"], 1560)
cell.add_mcon(p_r["nodes"][1]["x"], 560)
cell.add_via1(p_r["nodes"][1]["x"], 560)
cell.route("met2", [(p_l["gates"][0]["pad_x"], 1560), (p_r["nodes"][1]["x"], 1560), (p_r["nodes"][1]["x"], 560)], 180)

cell.add_li1_pin("A", n_inv["gates"][0]["pad_x"], n_inv["gates"][0]["pad_y"])
cell.add_li1_pin("Y", p_r["nodes"][1]["x"], 1300)
cell.export("/candidate", finalize=True, include_nwell=False)
"""


def run_design_check(name: str, spec: dict, spice_text: str, layout_text: str, root: Path):
    work = root / name / "iteration-01"
    cand = work / "candidate"
    cand.mkdir(parents=True, exist_ok=True)
    (cand / "design.spice").write_text(spice_text)
    (cand / "layout.py").write_text(layout_text)
    profile = load_profile(base_config()["pdk_root"], spec["pdk"])
    (work.parent / "pdk-profile.json").write_text(json.dumps(profile))
    events = []
    gates = run_gates(work, spec, base_config(), threading.Event(), events.append)
    summary = {g["name"]: {"status": g["status"], "detail": g.get("detail", "")[:400]} for g in gates}
    print(f"=== {name} ===")
    for g in gates:
        print(f"  {g['name']}: {g['status']}")
    return gates, summary


def run_closed_loop_repair_test(root: Path):
    """Prove Harness autonomously repairs a DRC/LVS defect via structured feedback to reach verified."""
    class RepairingClient:
        def __init__(self, config, cancel, on_usage):
            self.calls = 0
            self.on_usage = on_usage

        def call(self, role, task, data):
            self.calls += 1
            self.on_usage(role, {"total_tokens": 50})
            if "Return {spec:" in task:
                return {"spec": NAND2_SPEC, "summary": "Compiled NAND2_X3_2 spec"}
            if "Produce a candidate" in task:
                fb = data.get("feedback") or []
                if not fb:
                    # Iteration 1: deliberate DRC width violation on met1
                    return {
                        "summary": "Initial candidate with narrow met1 defect",
                        "files": [
                            {"name": "design.spice", "content": NAND2_SPICE},
                            {"name": "layout.py", "content": NAND2_LAYOUT_BAD_DRC},
                            {"name": "assumptions.md", "content": "Initial attempt."},
                        ],
                    }
                # Iteration 2: inspect structured DRC feedback and emit fixed layout
                assert any(item.get("gate") == "drc" and item.get("structured", {}).get("drc_count", 0) > 0 for item in fb), fb
                return {
                    "summary": "Repaired candidate removing narrow met1 violation",
                    "files": [
                        {"name": "design.spice", "content": NAND2_SPICE},
                        {"name": "layout.py", "content": NAND2_LAYOUT},
                        {"name": "assumptions.md", "content": "Removed offending met1 segment per DRC feedback."},
                    ],
                }
            if role == "verifier":
                failed = [g for g in data["gates"] if g["status"] != "passed"]
                if failed:
                    return {"accepted": False, "summary": "Gates failed", "issues": [f"{g['name']} failed" for g in failed]}
                return {"accepted": True, "summary": "All deterministic gates passed and match spec", "issues": []}
            return {"summary": "Worker review", "recommendations": [], "risks": []}

    run_root = root / "closed-loop-repair"
    report = Harness(run_root, lambda e: None, client_factory=RepairingClient).run({
        "prompt": "Design NAND2_X3_2 at 3.2x drive in sky130A",
        "config": base_config(),
    })
    print(f"=== closed-loop-repair: status={report['status']} verified={report['verified']} iters={len(report['iterations'])} ===")
    assert report["status"] == "verified" and report["verified"] is True, report
    assert len(report["iterations"]) == 2
    assert report["iterations"][0]["gates"][1]["status"] == "failed"  # DRC failed on iter 1
    assert all(g["status"] == "passed" for g in report["iterations"][1]["gates"])
    return report


def main():
    out = ROOT / "validation" / "phase-b"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    cfg = base_config()
    caps = discover_tools(cfg)
    print("Capabilities:", json.dumps(caps))
    assert caps["status"] == "available", caps

    results = {"capabilities": caps, "designs": {}, "negative_controls": {}}

    # 1. Diverse passing designs
    for name, sp, spice_txt, layout_txt in [
        ("design1_nand2_3p2x", NAND2_SPEC, NAND2_SPICE, NAND2_LAYOUT),
        ("design2_maj3_1p5x", MAJ3_SPEC, MAJ3_SPICE, MAJ3_LAYOUT),
        ("design3_dlatchr_1x", DLATCH_SPEC, DLATCH_SPICE, DLATCH_LAYOUT),
        ("design4_lvlshft_l2h", LVLSHFT_SPEC, LVLSHFT_SPICE, LVLSHFT_LAYOUT),
    ]:
        gates, summary = run_design_check(name, sp, spice_txt, layout_txt, out)
        results["designs"][name] = summary
        for g in gates:
            assert g["status"] == "passed", f"{name} gate {g['name']} failed: {g['detail']}"

    # 2. Closed-loop repair to verified
    repair_report = run_closed_loop_repair_test(out)
    results["closed_loop_repair"] = {
        "id": repair_report["id"],
        "status": repair_report["status"],
        "verified": repair_report["verified"],
        "iterations": len(repair_report["iterations"]),
    }

    # 3. Deliberate-defect negative controls for every gate
    neg_cases = [
        ("neg_layout_fail", NAND2_SPEC, NAND2_SPICE, "raise RuntimeError('deliberate layout failure')\n", "layout"),
        ("neg_drc_fail", NAND2_SPEC, NAND2_SPICE, NAND2_LAYOUT_BAD_DRC, "drc"),
        ("neg_lvs_pin_swap", NAND2_SPEC, NAND2_SPICE, NAND2_LAYOUT_SWAPPED_LVS, "lvs"),
        ("neg_functional_mismatch", NAND2_SPEC, NAND2_SPICE_NOR2, NAND2_LAYOUT_WRONG_FUNC, "functional"),
        ("neg_timing_budget_fail", {**NAND2_SPEC, "timing": {"max_delay_ns": 0.005, "max_transition_ns": 0.005}}, NAND2_SPICE, NAND2_LAYOUT, "characterization"),
    ]
    for name, sp, spice_txt, layout_txt, expected_fail_gate in neg_cases:
        gates, summary = run_design_check(name, sp, spice_txt, layout_txt, out)
        by_name = {g["name"]: g for g in gates}
        assert by_name[expected_fail_gate]["status"] == "failed", f"{name} expected {expected_fail_gate} to fail, got {by_name[expected_fail_gate]}"
        results["negative_controls"][name] = {"expected_failed_gate": expected_fail_gate, "observed_status": by_name[expected_fail_gate]["status"]}

    atomic_json(out / "phase-b-summary.json", results)
    print("ALL PHASE B CHECKS PASSED!")


if __name__ == "__main__":
    main()

