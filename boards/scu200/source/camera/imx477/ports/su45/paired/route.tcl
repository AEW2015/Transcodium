set_param general.maxThreads 6
set stage [file normalize ../../..]
set output [pwd]
open_project project/endpoints.xpr
add_files -norecurse [glob -directory $stage/platform *.sv *.v]
add_files -fileset constrs_1 [glob -directory $stage/platform *.xdc]
set_property SCOPED_TO_REF codec_clock_bridge [get_files $stage/platform/codec_clock_bridge.xdc]
add_files -fileset constrs_1 $stage/camera/camera-io.xdc
set_property top xilinx_pcie4_uscale_ep [get_filesets sources_1]
update_compile_order -fileset sources_1
set impl [get_runs impl_1]
set_property STRATEGY Congestion_SpreadLogic_medium $impl
set_property STEPS.ROUTE_DESIGN.ARGS.DIRECTIVE Explore $impl
set_property STEPS.PHYS_OPT_DESIGN.IS_ENABLED true $impl
launch_runs impl_1 -to_step write_bitstream -jobs 2
wait_on_run impl_1
if {![string match "*Complete*" [get_property STATUS $impl]]} {
    error "Implementation failed [get_property STATUS $impl]"
}
open_run impl_1
report_timing_summary -delay_type min_max -report_unconstrained -file timing.rpt
report_utilization -hierarchical -file hierarchy.rpt
report_route_status -file route_status.rpt
report_cdc -details -file cdc.rpt
report_methodology -file methodology.rpt
report_io -file io.rpt
report_clocks -file clocks.rpt
report_bus_skew -file bus_skew.rpt
report_drc -file drc.rpt
if {[llength [get_ports -quiet *lpddr*]] || [llength [get_cells -quiet -hier -filter {IS_BLACKBOX == 1}]]} {
    error "Unexpected memory pins or unresolved IP"
}
foreach name {sys_clk_p sys_clk_n sys_rst_n sys_diff_clock_clk_p sys_diff_clock_clk_n resetn} pin {AC6 AC5 D20 V28 U28 B24} {
    if {[get_property PACKAGE_PIN [get_ports $name]] ne $pin} {error "Wrong $name location"}
}
foreach delay {min max} {
    set slack [get_property SLACK [get_timing_paths -delay_type $delay -max_paths 1]]
    if {$slack < 0} {error "Timing failed $delay $slack"}
}
set images [glob -directory [get_property DIRECTORY $impl] *.pdi]
if {[llength $images] != 1} {error "Expected one SCU200 image"}
write_debug_probes -force $output/codec_shell.ltx
file copy -force [lindex $images 0] $output/codec_shell.pdi
puts "STREAM_PAIRED_ROUTE_OK"
