read_liberty /pdk/sky130A/libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_100C_1v80.lib
read_liberty /evidence/NAND2_X3_2__v1.lib
read_db /evidence/routed.odb
read_sdc /evidence/constraints.sdc
set_wire_rc -signal -layer met2
set_wire_rc -clock -layer met3
estimate_parasitics -global_routing
report_checks -path_delay max
report_checks -path_delay min
set_power_activity -input -activity 0.1
report_power -digits 6
puts "LOOP_WNS_MAX=[sta::worst_slack -max]"
puts "LOOP_WNS_MIN=[sta::worst_slack -min]"
puts "LOOP_CLOCKED=0"
