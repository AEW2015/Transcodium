create_clock -name board_125m -period 8.000 [get_ports clk_125m]
set_output_delay -clock [get_clocks board_125m] -max 0 [get_ports {observed[*]}]
set_output_delay -clock [get_clocks board_125m] -min 0 [get_ports {observed[*]}]
