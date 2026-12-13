from layout_helper import CellLayout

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
