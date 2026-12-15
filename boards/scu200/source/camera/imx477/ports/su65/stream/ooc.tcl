# Standalone encoder. Exercise only on-chip resources, with no IO placement.
set_param general.maxThreads 4
set part [lindex $argv 0]
set rtl [file normalize ../rtl]
read_verilog -sv [glob -directory $rtl *.sv]
set f [open stream.xdc w]
puts $f {create_clock -name codec -period 5.333 [get_ports clk]}
puts $f {set_input_delay 0.5 -clock codec [get_ports -filter {DIRECTION == IN && NAME != clk}]}
puts $f {set_output_delay 0.5 -clock codec [get_ports -filter {DIRECTION == OUT}]}
close $f
read_xdc stream.xdc
synth_design -part $part -mode out_of_context -top su65_av1_stream
report_utilization -hierarchical -file synth_hierarchy.rpt
report_utilization -file synth_util.rpt
write_checkpoint synth.dcp
opt_design
place_design
phys_opt_design
route_design
report_route_status -file route_status.rpt
report_utilization -file utilization.rpt
report_utilization -hierarchical -file hierarchy.rpt
report_timing_summary -report_unconstrained -file timing.rpt
write_checkpoint routed.dcp
puts "STREAM_OOC_FINISHED $part"
