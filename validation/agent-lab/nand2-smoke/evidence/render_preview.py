import json, os, pya
pdk_lyp = '/pdk/sky130A/libs.tech/klayout/tech/sky130A.lyp'
layout = pya.Layout()
layout.read("/candidate/design.gds")
top_name = 'NAND2_X3_2'
top = (layout.cell(top_name) if top_name else None) or layout.top_cell()
dbox = top.bbox().to_dtype(layout.dbu)
if dbox.empty():
    dbox = pya.DBox(0.0, 0.0, 2.0, 2.0)
margin = max(0.25, max(dbox.width(), dbox.height()) * 0.08)
view_box = pya.DBox(dbox.left - margin, dbox.bottom - margin, dbox.right + margin, dbox.top + margin)
view = pya.LayoutView()
view.show_layout(layout, False)
if os.path.isfile(pdk_lyp):
    view.load_layer_props(pdk_lyp)
view.add_missing_layers()
view.max_hier()
view.zoom_box(view_box)
view.save_image("/evidence/layout_preview.png", 960, 640)
meta = {
    'top_cell': top.name,
    'x0_um': view_box.left, 'y0_um': view_box.bottom,
    'x1_um': view_box.right, 'y1_um': view_box.top,
    'width_px': 960, 'height_px': 640,
    'cell_width_um': dbox.width(), 'cell_height_um': dbox.height(),
}
open("/evidence/layout_meta.json", 'w').write(json.dumps(meta, indent=2))
KNOWN = {(64,20):'nwell.drawing',(65,20):'diff.drawing',(65,44):'tap.drawing',(66,20):'poly.drawing',(66,44):'licon1.drawing',(95,20):'npc.drawing',(93,44):'nsdm.drawing',(94,20):'psdm.drawing',(67,20):'li1.drawing',(67,44):'mcon.drawing',(68,20):'met1.drawing',(68,5):'met1.label',(68,44):'via.drawing',(69,20):'met2.drawing',(69,5):'met2.label',(235,4):'prBoundary.boundary'}
shapes_out, labels_out = [], []
dbu_nm = layout.dbu * 1000.0
for li in layout.layer_indices():
    info = layout.get_info(li)
    lname = KNOWN.get((info.layer, info.datatype), f'L{info.layer}_{info.datatype}')
    it = top.begin_shapes_rec(li)
    while not it.at_end():
        sh = it.shape()
        tr = it.trans()
        if sh.is_box() or sh.is_polygon() or sh.is_path():
            b = sh.bbox().transformed(tr)
            if len(shapes_out) < 4000:
                shapes_out.append({'layer': lname, 'coords': [int(round(b.left*dbu_nm)), int(round(b.bottom*dbu_nm)), int(round(b.right*dbu_nm)), int(round(b.top*dbu_nm))]})
        elif sh.is_text():
            t = sh.text.transformed(tr)
            labels_out.append({'layer': lname, 'text': t.string, 'pos': [int(round(t.x*dbu_nm)), int(round(t.y*dbu_nm))]})
        it.next()
open("/evidence/gds_polygons.json", 'w').write(json.dumps({'top_cell': top.name, 'shapes': shapes_out, 'labels': labels_out}))
