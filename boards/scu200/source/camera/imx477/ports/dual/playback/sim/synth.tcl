# Optional out-of-context check. Run from an empty build directory.
set here [file dirname [file normalize [info script]]]
set stage [file normalize [lindex $argv 0]]
set_param general.maxThreads 2
create_project -in_memory -part xcsu200p-sbva1024-2-e
set_property XPM_LIBRARIES {XPM_FIFO XPM_MEMORY} [current_project]
read_verilog -sv [glob $stage/rtl/*.sv]
read_verilog -sv [list $stage/camera/rtl/imx477_av1_source.sv $stage/platform/stream_pair.sv]
read_verilog -sv [glob $here/../rtl/*.sv]
set xdc [open playback.xdc w]
puts $xdc {create_clock -period 5.333 -name codec [get_ports clk]}
close $xdc
read_xdc playback.xdc
synth_design -mode out_of_context -top cam8_ddr -part xcsu200p-sbva1024-2-e
if {[llength [get_cells -hierarchical -filter {IS_BLACKBOX == 1}]]} {error "Unresolved cells"}
report_utilization -hierarchical -file hierarchy.rpt
report_timing_summary -file synth_timing.rpt
puts "CAM8_DDR_SYNTH_OK"
