lassign $argv root constraints
set top avc_pcm_uart
set here $root/tests/codec-coverage/board
set_param general.maxThreads 1
read_verilog -sv [list $root/rtl/avc/avc_pcm.sv $root/rtl/avc/avc_pcm_selftest.sv $here/uart_bytes.sv $here/avc_pcm_uart.sv]
read_xdc $constraints
synth_design -top $top -part xcsu200p-sbva1024-2-e
opt_design
place_design
route_design
report_timing_summary -report_unconstrained -file timing.rpt
report_utilization -file utilization.rpt
report_route_status -file route_status.rpt
report_drc -file drc.rpt
set setup [get_property SLACK [get_timing_paths -delay_type max -max_paths 1]]
set hold [get_property SLACK [get_timing_paths -delay_type min -max_paths 1]]
if {$setup < 0 || $hold < 0} {error "AVC UART timing failed: setup=$setup hold=$hold"}
write_bitstream -force scu200-avc-pcm-uart.bit
puts "SCU200_AVC_UART_BITSTREAM_PASS setup=$setup hold=$hold"
