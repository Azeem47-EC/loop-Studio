from layout_helper import CellLayout

cell = CellLayout("PE_FMA_CELL_X1_5", track_height=16, width_sites=21)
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
