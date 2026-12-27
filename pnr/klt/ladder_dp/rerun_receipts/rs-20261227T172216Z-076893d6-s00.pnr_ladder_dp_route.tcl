read_db /var/tmp/eda-job-rs-20261227T172216Z-076893d6-s00/src/pnr/klt/ladder_dp/.klt/place-and-route/ladder_dp_cts.odb
read_liberty /var/tmp/eda-job-rs-20261227T172216Z-076893d6-s00/src/pnr/klt/ladder_dp/.pdk-store/ciel/gf180mcu/versions/54435919abffb937387ec956209f9cf5fd2dfbee/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/lib/gf180mcu_fd_sc_mcu7t5v0__tt_025C_5v00.lib
set_cmd_units -time ns -capacitance pF
set klt_root [get_ports -quiet clk]
if {[llength $klt_root] != 1 || ![string equal [get_full_name $klt_root] clk]} {
    error [format {cannot resolve clock port '%s'} clk]
}
create_clock -name clk -period 81.38 $klt_root
set klt_clock_port [get_ports clk]
set klt_non_clock_inputs [lsearch -inline -all -not -exact [all_inputs] $klt_clock_port]
set_input_delay 16.28 -clock clk $klt_non_clock_inputs
set_output_delay 16.28 -clock clk [all_outputs]
set_routing_layers -signal Metal2-Metal5
global_route -verbose -congestion_report_file /var/tmp/eda-job-rs-20261227T172216Z-076893d6-s00/src/pnr/klt/ladder_dp/.klt/place-and-route/ladder_dp_route_congestion.rpt
file delete -force /var/tmp/eda-job-rs-20261227T172216Z-076893d6-s00/src/pnr/klt/ladder_dp/.klt/place-and-route/ladder_dp_route_pass_0_drc.rpt /var/tmp/eda-job-rs-20261227T172216Z-076893d6-s00/src/pnr/klt/ladder_dp/.klt/place-and-route/ladder_dp_route_pass_0_maze.log
utl::push_metrics_stage "route_pass:0__{}"
detailed_route -output_drc /var/tmp/eda-job-rs-20261227T172216Z-076893d6-s00/src/pnr/klt/ladder_dp/.klt/place-and-route/ladder_dp_route_pass_0_drc.rpt -output_maze /var/tmp/eda-job-rs-20261227T172216Z-076893d6-s00/src/pnr/klt/ladder_dp/.klt/place-and-route/ladder_dp_route_pass_0_maze.log -or_seed 1
utl::pop_metrics_stage
repair_antennas gf180mcu_fd_sc_mcu7t5v0__antenna
file delete -force /var/tmp/eda-job-rs-20261227T172216Z-076893d6-s00/src/pnr/klt/ladder_dp/.klt/place-and-route/ladder_dp_route_drc.rpt /var/tmp/eda-job-rs-20261227T172216Z-076893d6-s00/src/pnr/klt/ladder_dp/.klt/place-and-route/ladder_dp_route_maze.log
detailed_route -output_drc /var/tmp/eda-job-rs-20261227T172216Z-076893d6-s00/src/pnr/klt/ladder_dp/.klt/place-and-route/ladder_dp_route_drc.rpt -output_maze /var/tmp/eda-job-rs-20261227T172216Z-076893d6-s00/src/pnr/klt/ladder_dp/.klt/place-and-route/ladder_dp_route_maze.log -or_seed 1
puts "===KLT_ANTENNA_VIOLATIONS_BEGIN==="
check_antennas
puts "===KLT_ANTENNA_VIOLATIONS_END==="
puts "===KLT_ROUTING_COMPLETENESS_BEGIN==="
set klt_block [ord::get_db_block]
set klt_total 0
set klt_unrouted 0
foreach klt_net [$klt_block getNets] {
  if {[$klt_net getSigType] ne "SIGNAL"} continue
  set klt_pins [expr {[llength [$klt_net getITerms]] + [llength [$klt_net getBTerms]]}]
  if {$klt_pins < 2} continue
  incr klt_total
  if {[$klt_net getWire] eq "NULL"} { incr klt_unrouted }
}
puts "KLT_ROUTING_COMPLETENESS signal_nets=$klt_total unrouted=$klt_unrouted"
puts "===KLT_ROUTING_COMPLETENESS_END==="
filler_placement {gf180mcu_fd_sc_mcu7t5v0__fill_64 gf180mcu_fd_sc_mcu7t5v0__fill_32 gf180mcu_fd_sc_mcu7t5v0__fill_16 gf180mcu_fd_sc_mcu7t5v0__fill_8 gf180mcu_fd_sc_mcu7t5v0__fill_4 gf180mcu_fd_sc_mcu7t5v0__fill_2 gf180mcu_fd_sc_mcu7t5v0__fill_1}
global_connect
estimate_parasitics -global_routing
report_worst_slack_metric -setup
report_tns_metric -setup
report_worst_slack_metric -hold
report_design_area_metrics
report_fmax_metric
report_power_metric
report_clock_skew_metric -setup
set klt_roots [dict create]
foreach clk [all_clocks] {dict set klt_roots [get_name $clk] $clk}
foreach port [list clk] {
    set clk [dict get $klt_roots $port]
    set key [binary encode hex [encoding convertto utf-8 $port]]
    utl::metric_float clock__period_ns__$key [get_property $clk period]
    utl::metric_integer clock__registers__$key [llength [all_registers -clock $clk]]
}
puts "===KLT_SETUP_VIOLATIONS_BEGIN==="
report_check_types -max_delay -recovery -clock_gating_setup -violators -format end
puts "===KLT_SETUP_VIOLATIONS_END==="
puts "===KLT_HOLD_VIOLATIONS_BEGIN==="
report_check_types -min_delay -removal -clock_gating_hold -violators -format end
puts "===KLT_HOLD_VIOLATIONS_END==="
write_def /var/tmp/eda-job-rs-20261227T172216Z-076893d6-s00/src/pnr/klt/ladder_dp/.klt/place-and-route/ladder_dp.def
write_verilog /var/tmp/eda-job-rs-20261227T172216Z-076893d6-s00/src/pnr/klt/ladder_dp/.klt/place-and-route/ladder_dp.v -remove_cells {gf180mcu_fd_sc_mcu7t5v0__filltie gf180mcu_fd_sc_mcu7t5v0__endcap gf180mcu_fd_sc_mcu7t5v0__fill_64 gf180mcu_fd_sc_mcu7t5v0__fill_32 gf180mcu_fd_sc_mcu7t5v0__fill_16 gf180mcu_fd_sc_mcu7t5v0__fill_8 gf180mcu_fd_sc_mcu7t5v0__fill_4 gf180mcu_fd_sc_mcu7t5v0__fill_2 gf180mcu_fd_sc_mcu7t5v0__fill_1}
write_db /var/tmp/eda-job-rs-20261227T172216Z-076893d6-s00/src/pnr/klt/ladder_dp/.klt/place-and-route/ladder_dp_route.odb
