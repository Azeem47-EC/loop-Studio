from layout_helper import CellLayout

cell = CellLayout("NAND2_X3_2", track_height=16, width_sites=6)
x_act = cell.add_tap_column(0, vdd="VPWR", vss="VGND") + 200
ng = cell.place_mos_group("nfet", x0_nm=x_act, y_center_nm=540, w_um=0.65, l_um=0.15, gates=["A", "B"], series=True, poly_pad_y_nm=1150)
pg = cell.place_mos_group("pfet", x0_nm=x_act, y_center_nm=4500, w_um=0.90, l_um=0.15, gates=["A", "B"], series=False)

for idx, name in enumerate(["A", "B"]):
    gx_n = ng["gates"][idx]["x"]
    gx_p = pg["gates"][idx]["x"]
    cell.box("poly.drawing", gx_n - 75, ng["gates"][idx]["pad_y"], gx_n + 75, pg["gates"][idx]["y_bot"])
    if gx_n != gx_p:
        cell.box("poly.drawing", min(gx_n, gx_p) - 75, pg["gates"][idx]["y_bot"] - 150, max(gx_n, gx_p) + 75, pg["gates"][idx]["y_bot"])
    cell.add_li1_pin(name, ng["gates"][idx]["pad_x"], ng["gates"][idx]["pad_y"])
    access_x = ng["gates"][idx]["pad_x"] + (-400 if idx == 0 else 400)
    cell.route("li1", [(ng["gates"][idx]["pad_x"], ng["gates"][idx]["pad_y"]), (access_x, ng["gates"][idx]["pad_y"])], 170)
    cell.add_mcon(access_x, ng["gates"][idx]["pad_y"])
    cell.add_met1_pin(name, access_x, ng["gates"][idx]["pad_y"])

cell.route("li1", [(ng["nodes"][0]["x"], 0), (ng["nodes"][0]["x"], ng["nodes"][0]["y"])], 170)
cell.route("li1", [(pg["nodes"][0]["x"], pg["nodes"][0]["y"]), (pg["nodes"][0]["x"], cell.cell_h_nm)], 170)
cell.route("li1", [(pg["nodes"][2]["x"], pg["nodes"][2]["y"]), (pg["nodes"][2]["x"], cell.cell_h_nm)], 170)
cell.add_mcon(ng["nodes"][2]["x"], ng["nodes"][2]["y"])
cell.add_mcon(pg["nodes"][1]["x"], pg["nodes"][1]["y"])
cell.route("met1", [(ng["nodes"][2]["x"], ng["nodes"][2]["y"]), (pg["nodes"][1]["x"], ng["nodes"][2]["y"]), (pg["nodes"][1]["x"], pg["nodes"][1]["y"])], 200)
cell.add_met1_pin("Y", pg["nodes"][1]["x"], 2700)

cell.add_power_rails(vdd="VPWR", vss="VGND")
cell.export("/candidate")
