# SCU200 Rev B schematic sheets 6–8 and RevB1 XDC. The refclk comes from P1.
set_property PACKAGE_PIN AC6 [get_ports sys_clk_p]
set_property PACKAGE_PIN AC5 [get_ports sys_clk_n]
set_property PACKAGE_PIN D20 [get_ports sys_rst_n]
set_property IOSTANDARD LVCMOS18 [get_ports sys_rst_n]
# G30 SCU200 Rev B external reset
set_property PACKAGE_PIN B24 [get_ports resetn]
set_property IOSTANDARD LVCMOS33 [get_ports resetn]
