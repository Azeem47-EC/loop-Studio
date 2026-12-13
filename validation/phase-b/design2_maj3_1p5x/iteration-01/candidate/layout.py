from layout_helper import CellLayout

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
