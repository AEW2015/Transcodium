set depth [lindex $argv 0]
if {$depth ni {2 3}} {error "Expected two or three descriptors"}

set tests [file dirname [file normalize [info script]]]
set_param general.maxThreads 1
read_verilog -sv [file join $tests .. rtl common codec_descriptor_queue.sv]
read_xdc [file join $tests descriptor_queue_ooc.xdc]
synth_design -mode out_of_context -top codec_descriptor_queue -part xcsu200p-sbva1024-2-e -generic DEPTH=$depth
opt_design
place_design
phys_opt_design
route_design
report_timing_summary -report_unconstrained -file "queue-timing-$depth.rpt"
report_utilization -file "queue-utilization-$depth.rpt"
set setup [get_property SLACK [get_timing_paths -delay_type max -max_paths 1]]
set hold [get_property SLACK [get_timing_paths -delay_type min -max_paths 1]]
puts "CODEC_QUEUE_OOC_ROUTED depth=$depth setup=$setup hold=$hold"
