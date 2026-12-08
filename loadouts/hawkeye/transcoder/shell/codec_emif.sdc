create_clock -name board_125m -period 8.000 [get_ports clk_125m]
derive_pll_clocks
set board_clk [get_clocks -include_generated_clocks board_125m]
set a_derived [get_clocks -nowarn -include_generated_clocks {bank_a_emif|*ref_clock}]
set b_derived [get_clocks -nowarn -include_generated_clocks {bank_b_emif|*ref_clock}]
if {[get_collection_size $a_derived] == 0 || [get_collection_size $b_derived] == 0} {
    post_message -type critical_warning "Resolve both EMIF clock collections against the fitted clock report"
} else {
    set_clock_groups -asynchronous -group $board_clk -group $a_derived -group $b_derived
}
set_false_path -to [get_ports a_clock_feedback]
# AXI pins on this stand-alone probe are virtual. A composed shell constrains
# the physical producers, consumers and their CDCs in its board SDC.
