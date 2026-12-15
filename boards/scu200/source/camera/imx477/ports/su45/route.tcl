# Physical implementation of the complete 187.5 MHz camera and stream pins.
set_param general.maxThreads 5
set stage [pwd]
open_project project/camera.xpr
if {[get_property PART [current_project]] ne "xcsu45p-sbvd529-2-i"} {error "Unexpected device"}
add_files -norecurse $stage/camera_top.sv
add_files -fileset constrs_1 $stage/camera.xdc
set_property top su45_camera_top [get_filesets sources_1]
update_compile_order -fileset sources_1
set impl [get_runs impl_1]
set_property STRATEGY Congestion_SpreadLogic_medium $impl
set_property STEPS.PHYS_OPT_DESIGN.IS_ENABLED true $impl
set_property STEPS.ROUTE_DESIGN.ARGS.DIRECTIVE Explore $impl
launch_runs impl_1 -to_step write_bitstream -jobs 2
wait_on_run impl_1
if {![string match "*Complete*" [get_property STATUS $impl]]} {
    error "Implementation failed [get_property STATUS $impl]"
}
open_run impl_1
report_timing_summary -delay_type min_max -report_unconstrained -file timing.rpt
report_utilization -hierarchical -file hierarchy.rpt
report_utilization -file utilization.rpt
report_route_status -file route_status.rpt
report_cdc -details -file cdc.rpt
report_methodology -file methodology.rpt
report_io -file io.rpt
report_clocks -file clocks.rpt
report_bus_skew -file bus_skew.rpt
report_drc -file drc.rpt
if {[llength [get_cells -hier -filter {IS_BLACKBOX == 1}]]} {error "Unresolved IP"}
foreach pin [get_ports] {
    if {[get_property PACKAGE_PIN $pin] eq ""} {error "Unassigned port $pin"}
    if {[regexp -nocase {pcie|lpddr|hyper|raw} $pin]} {error "Unexpected interface $pin"}
}
set pins [get_ports {byte_data[*] byte_valid byte_first byte_last byte_key byte_abort error}]
if {[llength $pins] != 14} {error "Missing byte interface"}
foreach delay {min max} {
    set paths [get_timing_paths -delay_type $delay -max_paths 1]
    if {![llength $paths] || [get_property SLACK $paths] < 0} {error "Timing failed $delay"}
    foreach pin $pins {
        set path [get_timing_paths -delay_type $delay -to $pin -max_paths 1]
        if {![llength $path] || [get_property SLACK $path] < 0} {error "Output timing failed $delay $pin"}
    }
    report_timing -delay_type $delay -to $pins -max_paths 14 -file outputs_$delay.rpt
}
set images [glob -directory [get_property DIRECTORY $impl] *.pdi]
if {[llength $images] != 1} {error "Expected one SU45P image"}
write_debug_probes -force $stage/su45_camera.ltx
file copy -force [lindex $images 0] $stage/su45_camera.pdi
puts "SU45_ROUTE_OK"
