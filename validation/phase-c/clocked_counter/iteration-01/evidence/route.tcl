read_lef /pdk/sky130A/libs.ref/sky130_fd_sc_hd/techlef/sky130_fd_sc_hd__nom.tlef
read_lef -library /pdk/sky130A/libs.ref/sky130_fd_sc_hd/lef/sky130_fd_sc_hd.lef
read_liberty /pdk/sky130A/libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib
read_verilog /evidence/mapped.v
link_design COUNT4
initialize_floorplan -die_area {0 0 90.0000 90.0000} -core_area {5 5 85.0000 85.0000} -site unithd
make_tracks
set_wire_rc -signal -layer met2
set_wire_rc -clock -layer met3
read_sdc /evidence/constraints.sdc
place_pins -hor_layers met3 -ver_layers met2
global_placement -density 0.35000
detailed_placement
clock_tree_synthesis -buf_list sky130_fd_sc_hd__clkbuf_4
detailed_placement
check_placement -verbose
global_route -guide_file /evidence/route.guide
detailed_route -output_drc /evidence/route_drc.rpt
write_def /evidence/routed.def
write_db /evidence/routed.odb
set block [ord::get_db_block]
set dbu [[ord::get_db_tech] getDbUnitsPerMicron]
set area 0
set cell_count 0
foreach inst [$block getInsts] {
  set master [$inst getMaster]
  set area [expr {$area + [$master getWidth] * [$master getHeight]}]
  incr cell_count
}
puts "LOOP_CELL_COUNT=$cell_count"
puts "LOOP_AREA_UM2=[expr {$area / double($dbu * $dbu)}]"
puts "LOOP_ROUTE_DONE=1"
