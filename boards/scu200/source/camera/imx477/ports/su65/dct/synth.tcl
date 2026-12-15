# Isolated arithmetic resource check on the SCU200 part.
set_param general.maxThreads 2
read_verilog -sv serial.sv
synth_design -top su65_dct -part xcsu200p-sbva1024-2-e -mode out_of_context
create_clock -name codec -period 5.333 [get_ports clk]
report_utilization -file utilization.rpt
report_timing_summary -max_paths 3 -file timing.rpt
