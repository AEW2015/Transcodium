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

set board_clock [get_clocks -include_generated_clocks clk_125m]
set sfp_clock [get_clocks -nowarn -include_generated_clocks {Gck0 sfp_gck0_fabric}]
set ddr_a [get_clocks -include_generated_clocks a_memory_ref_clock]
set ddr_b [get_clocks -include_generated_clocks b_memory_ref_clock]
set pcie_clock [get_clocks -nowarn -include_generated_clocks {pcie_refclk pcie|*}]
set jtag_clock [get_clocks -include_generated_clocks altera_reserved_tck]
foreach name {board_clock sfp_clock ddr_a ddr_b pcie_clock jtag_clock} {
    if {[get_collection_size [set $name]] == 0} {
        post_message -type critical_warning "Missing static shell clock collection: $name"
    }
}
# Bank A receives the board PLL reference through the E15 -> D15 loop.
# The codec and EMIF controller exchange data through asynchronous FIFOs and
# bundled handshakes. An externally routed reference has no defined modeled phase.
# The CDC SDC still bounds the payload and Gray-pointer delay and skew.
set clock_groups {}
foreach group [list $board_clock $ddr_a $sfp_clock $ddr_b $pcie_clock $jtag_clock] {
    if {[get_collection_size $group] != 0} {
        lappend clock_groups -group $group
    }
}
set_clock_groups -asynchronous {*}$clock_groups

set tx_enable_capture [get_registers -nowarn {sfp|*|tx_enable_meta}]
set rx_lock_capture [get_registers -nowarn {sfp|*|rx_block_lock_meta}]
if {[get_collection_size $tx_enable_capture] == 2 && [get_collection_size $rx_lock_capture] == 2} {
    set_false_path -from $board_clock -to $tx_enable_capture
    set_false_path -to $rx_lock_capture
} else {
    post_message -type critical_warning "Expected two SFP TX enable and two RX lock synchronizers"
}

set pcie_status_meta [get_registers -nowarn {pcie|status_meta[*]}]
if {[get_collection_size $pcie_status_meta] > 0} {
    set_false_path -from [get_ports pcie_perst] -to $pcie_status_meta
}

foreach port {altera_reserved_tdi altera_reserved_tms} {
    set_input_delay -clock $jtag_clock -clock_fall -add_delay -max 0.550 [get_ports $port]
    set_input_delay -clock $jtag_clock -clock_fall -add_delay -min -0.550 [get_ports $port]
}
set_output_delay -clock $jtag_clock -clock_fall -add_delay -max 0.550 [get_ports altera_reserved_tdo]
set_output_delay -clock $jtag_clock -clock_fall -add_delay -min -0.550 [get_ports altera_reserved_tdo]

set_false_path -from [get_ports {sfp_mod_abs_b sfp_mod_abs_c sfp_rx_los_b sfp_rx_los_c sfp_tx_fault_b sfp_tx_fault_c}]
set clock_i2c [get_ports {clock_scl clock_sda}]
set_false_path -from $clock_i2c
set static_pins [get_ports {a_clock_feedback sfp_tx_disable_b sfp_tx_disable_c clock_scl clock_sda}]
create_clock -name static_outputs -period 100.000
set_clock_latency -source 0 [get_clocks static_outputs]
set_output_delay -clock [get_clocks static_outputs] -max 0 $static_pins
set_output_delay -clock [get_clocks static_outputs] -min 0 $static_pins
set_false_path -to $static_pins

# Enumerate indexed bus members only. The local source_response_valid flop
# belongs to the handshake, not to the cross-domain response data.
proc hawkeye_bound_bus {instance role indices} {
    set expected {}
    foreach bit $indices {lappend expected [format {%s|%s[%d]} $instance $role $bit]}
    set stem "${instance}|${role}"
    set logical {}
    foreach_in_collection node [get_registers -no_duplicates -nowarn "${stem}*"] {
        set name [get_node_info -name $node]
        if {[string first $stem $name] == 0 && [regexp {^\[[0-9]+\]$} [string range $name [string length $stem] end]]} {
            lappend logical $name
        }
    }
    if {[llength $indices] == 0 || [lsort $logical] ne [lsort $expected]} {
        error "HawkEye different vector bits at $stem, expected [llength $expected], got [llength $logical]"
    }
    set selected {}
    foreach_in_collection node [get_registers -no_duplicates -nowarn $expected] {
        lappend selected [get_node_info -name $node]
    }
    if {[lsort $selected] ne [lsort $expected]} {
        error "HawkEye cannot address literal bus members at $stem"
    }
    return [get_registers -nowarn $expected]
}
proc hawkeye_bound_pair {instance launch capture period indices} {
    set src [hawkeye_bound_bus $instance $launch $indices]
    set dst [hawkeye_bound_bus $instance $capture $indices]
    set_net_delay -from $src -to $dst -max -get_value_from_clock_period $period -value_multiplier 0.8
    set_max_skew -from $src -to $dst -get_skew_value_from_clock_period $period -skew_value_multiplier 0.8
    post_message -type info "HawkEye exact CDC $instance $launch to $capture logical=[llength $indices] physical=[get_collection_size $src]/[get_collection_size $dst]"
}
# Fail on activation of the unused legacy relay. Its CDC then needs a fresh audit.
if {[get_collection_size [get_registers -no_duplicates -nowarn {*host_memory*relay*}]] != 0} {
    error "HawkEye legacy memory relay present. Review relay crossings."
}
hawkeye_bound_pair {bar0_mailbox|request_bridge} request_hold target_request dst_clock_period {0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32 33 34 35 36 37 38 39 40}
hawkeye_bound_pair {bar0_mailbox|request_bridge} response_hold source_response dst_clock_period {0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32}
hawkeye_bound_pair {jtag_mailbox|scan|request_bridge} request_hold target_request dst_clock_period {0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32 33 34 35 36 37 38 39 40}
hawkeye_bound_pair {jtag_mailbox|scan|request_bridge} response_hold source_response dst_clock_period {0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32}

hawkeye_bound_pair {startup_jtag|port|scan|request_bridge} request_hold target_request dst_clock_period {0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32 33 34 35 36 37 38 39 40}
hawkeye_bound_pair {startup_jtag|port|scan|request_bridge} response_hold source_response dst_clock_period {0 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32}
