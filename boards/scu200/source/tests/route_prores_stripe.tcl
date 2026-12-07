lassign $argv top lanes parallel_idct
if {$top ni {prores_transcode_axi prores_transcode_stripe prores_transcode_stripe_wide prores_transcode_stripe_dual}} {
    error "Select a ProRes transcode top"
}
if {$lanes eq ""} {set lanes [expr {$top in {prores_transcode_stripe_wide prores_transcode_stripe_dual} ? 4 : 2}]}
if {$lanes ni {2 3 4 5}} {error "Select two to five entropy lanes"}
set tests [file dirname [file normalize [info script]]]
set rtl $tests/../rtl

set_param general.maxThreads 2
read_verilog -sv [concat [glob $rtl/common/*.sv] [glob $rtl/prores/*.sv]]
read_xdc [file join $tests prores_stripe_ooc.xdc]
set codec_parameters [list -generic DECODER_LANES=$lanes]
if {$parallel_idct ne "" && $parallel_idct ni {0 1}} {error "Set parallel IDCT passes to 0 or 1"}
if {$top ne "prores_transcode_axi" && $parallel_idct ne ""} {
    lappend codec_parameters -generic PARALLEL_IDCT_PASSES=$parallel_idct
}
if {$top eq "prores_transcode_axi"} {
    lappend codec_parameters -generic READ_BURST_BEATS=32 -generic WRITE_GATHER_LINES=16
}
synth_design -mode out_of_context -top $top -part xcsu200p-sbva1024-2-e {*}$codec_parameters
report_utilization -file "${top}-synth-utilization.rpt"
opt_design
place_design
phys_opt_design
route_design
report_route_status -file "${top}-route-status.rpt"
report_timing_summary -report_unconstrained -file "${top}-timing.rpt"
report_utilization -hierarchical -file "${top}-utilization.rpt"
set setup [get_property SLACK [get_timing_paths -delay_type max -max_paths 1]]
set hold [get_property SLACK [get_timing_paths -delay_type min -max_paths 1]]
puts "PRORES_OOC_ROUTED top=$top setup=$setup hold=$hold"
