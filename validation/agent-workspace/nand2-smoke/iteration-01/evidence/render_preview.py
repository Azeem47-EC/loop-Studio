import os, pya, json
pdk_lyp = '/pdk/sky130A/libs.tech/klayout/tech/sky130A.lyp'
layout = pya.Layout()
layout.read("/candidate/design.gds")
top_name = None
top = (layout.cell(top_name) if top_name else None) or layout.top_cell()
dbox = top.bbox().to_dtype(layout.dbu)
margin = max(0.3, max(dbox.width(), dbox.height()) * 0.08)
dbox = pya.DBox(dbox.left - margin, dbox.bottom - margin, dbox.right + margin, dbox.top + margin)
with open('/evidence/layout_preview_bounds.json', 'w') as stream:
    json.dump({'left': dbox.left, 'bottom': dbox.bottom, 'right': dbox.right, 'top': dbox.top}, stream)
view = pya.LayoutView()
view.show_layout(layout, False)
if os.path.isfile(pdk_lyp):
    view.load_layer_props(pdk_lyp)
view.add_missing_layers()
view.max_hier()
view.zoom_box(dbox)
view.save_image("/evidence/layout_preview.png", 960, 960)
