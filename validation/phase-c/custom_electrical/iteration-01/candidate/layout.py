from layout_helper import CellLayout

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
