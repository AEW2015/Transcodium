create_clock -name codec_clk -period 5.000 [get_ports clk]
set_input_delay -clock codec_clk 0.5 [get_ports -filter {DIRECTION == IN && NAME != clk}]
set_output_delay -clock codec_clk 0.5 [all_outputs]
