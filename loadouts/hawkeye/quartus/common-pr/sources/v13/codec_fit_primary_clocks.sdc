# The PCIe/EMIF IP may already have created the primary clocks by port name.
foreach {clock_name period} {
    clk_125m 8.000 Gck0 6.400 a_memory_ref_clock 5.000 b_memory_ref_clock 5.000
    altera_reserved_tck 33.333
} {
    if {[get_collection_size [get_clocks -nowarn $clock_name]] == 0} {
        create_clock -name $clock_name -period $period [get_ports $clock_name]
    }
}

set sfp_fref [get_nodes -nowarn {sfp|tx_pll|*_fpll_lc_fref}]
if {[get_collection_size $sfp_fref] == 1} {
    create_generated_clock -name sfp_gck0_fabric -source [get_ports Gck0] -divide_by 1 $sfp_fref
} else {
    post_message -type critical_warning "Expected one SFP ATX fabric reference tap"
}
derive_pll_clocks
