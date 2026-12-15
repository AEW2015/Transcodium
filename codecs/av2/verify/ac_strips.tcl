# Isolated SU45P resource check. Run in an empty build directory with
# vivado -mode batch -nojournal -source /path/to/verify/ac_strips.tcl
# Only internal paths are relevant. Clock placement and external I/O timing
# are properties of the integrated design.
set_param general.maxThreads 4
set rtl [file normalize [file join [file dirname [info script]] .. rtl]]
read_verilog -sv [list $rtl/av2_ac_forward.sv $rtl/av2_ac_strips.sv]
set channel [open clock.xdc {WRONLY CREAT EXCL}]
puts $channel {create_clock -name cam -period 5.333 [get_ports clk]}
close $channel
read_xdc clock.xdc
synth_design -top av2_ac_strips -mode out_of_context -part xcsu45p-sbvd529-2-i
report_utilization -file synth-util.rpt
report_utilization -hierarchical -file synth-hier.rpt
report_timing_summary -file synth-timing.rpt
opt_design
place_design
phys_opt_design
route_design
report_timing_summary -delay_type min_max -file route-timing.rpt
report_utilization -file route-util.rpt
report_utilization -hierarchical -file route-hier.rpt
report_route_status -file route-status.rpt
foreach delay {min max} {
    set paths [get_timing_paths -delay_type $delay -max_paths 1]
    if {![llength $paths] || [get_property SLACK $paths] < 0} {error "Timing failed $delay"}
}
puts "AV2_AC_STRIPS_OOC_PASS"
