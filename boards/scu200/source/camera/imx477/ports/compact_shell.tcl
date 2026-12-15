# The cam5 host owns the queues. There is no application firmware to execute.
# Keep the preset clock/reset and physical LPDDR controller, including its
# calibration and debug connections. Leave J31 I2C under the camera VIO.
foreach p {dip_switches_8bits led_8bits push_buttons_5bits iic uartb uartc uart0} {
    delete_bd_objs [get_bd_intf_ports $p]
}
foreach c {microblaze_riscv_0_local_memory microblaze_riscv_0
           microblaze_riscv_0_axi_periph microblaze_riscv_0_axi_intc
           microblaze_riscv_0_ilconcat mdm_1 pmcbridge_0 axi_timer_0
           axi_gpio_0 axi_gpio_1 axi_iic_0 axi_uartlite_0 axi_uartlite_1 axi_uartlite_2} {
    delete_bd_objs [get_bd_cells $c]
}
# All of the input, result, source and LAST surfaces lie below 0xc0000000.
delete_bd_objs [get_bd_intf_nets axi_smc_M01_AXI]
set_property CONFIG.NUM_MI 1 [get_bd_cells axi_smc]
puts "COMPACT_SCU200 LPDDR S0 only, no processor or peripheral fabric"
foreach n {axi_iic_0_iic2intc_irpt axi_timer_0_interrupt axi_uartlite_0_interrupt
           axi_uartlite_1_interrupt axi_uartlite_2_interrupt mdm_1_Debug_SYS_Rst
           microblaze_riscv_0_xlconcat_dout} {
    set obsolete [get_bd_nets -quiet $n]
    if {[llength $obsolete]} {delete_bd_objs $obsolete}
}
set debug_idle [create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant debug_idle]
set_property CONFIG.CONST_VAL 0 $debug_idle
connect_bd_net [get_bd_pins $debug_idle/dout] [get_bd_pins rst_clk_wiz_1_100M/mb_debug_sys_rst]
