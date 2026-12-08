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
# Bank A receives the board clock's 200 MHz PLL output through E15 -> D15.
# Keep those clock families together so TimeQuest still analyzes their paths.
set board_and_ddr_a [add_to_collection $board_clock $ddr_a]
set clock_groups {}
foreach group [list $board_and_ddr_a $sfp_clock $ddr_b $pcie_clock $jtag_clock] {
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

# The handshake synchronizes a toggle; its payload stays stable between source
# launch and destination capture. Constrain relative skew and absolute delay.
proc hawkeye_mailbox_cdc {instance} {
    foreach {launch capture} {request_hold target_request response_hold source_response} {
        set src [get_registers -nowarn "${instance}${launch}*"]
        set dst [get_registers -nowarn "${instance}${capture}*"]
        if {[get_collection_size $src] == 0 || [get_collection_size $dst] == 0} {
            post_message -type critical_warning "Mailbox CDC collection missing for ${instance}${launch} to ${capture}"
        } else {
            set_net_delay -from $src -to $dst -max -get_value_from_clock_period dst_clock_period -value_multiplier 0.8
            set_max_skew -from $src -to $dst -get_skew_value_from_clock_period dst_clock_period -skew_value_multiplier 0.8
        }
    }
}
hawkeye_mailbox_cdc *bar0_mailbox*request_bridge*
hawkeye_mailbox_cdc {*host_memory*banks[0]*relay*}
hawkeye_mailbox_cdc {*jtag_mailbox*scan*request_bridge*|}

# Bank A idle is sampled by a two-flop synchronizer. Cut the archived
# cross-clock setup path to the first sampling stage and retain stage 0 to 1.
set a_ready_sampled 0
foreach_in_collection endpoint [get_registers -nowarn {ready_meta*}] {
    set name [get_node_info -name $endpoint]
    set first_stage {ready_meta[0]}
    if {$name eq $first_stage || [string first "$first_stage~DUPLICATE" $name] == 0} {
        set_false_path -from $ddr_a -to $endpoint
        incr a_ready_sampled
    }
}
if {$a_ready_sampled == 0} {
    post_message -type critical_warning "PCM v3 Bank A idle first sampling stage is absent"
}

# The v2 hold failure is the Bank A response bundle. The source holds its
# response until the return toggle is observed. Existing bundled skew and
# max-net-delay bounds remain active. Keep the request and all local checks.
set a_reply_source [get_registers -nowarn {*host_memory*banks[0]*relay*response_hold*}]
set a_reply_sink [get_registers -nowarn {*host_memory*banks[0]*relay*source_response*}]
if {[get_collection_size $a_reply_source] == 0 || [get_collection_size $a_reply_sink] == 0} {
    post_message -type critical_warning "PCM v3 Bank A mailbox response selectors are empty"
} else {
    set_false_path -hold -from $a_reply_source -to $a_reply_sink
}

# Bounded held-payload timing for passive ingress JTAG snapshots.
foreach instance {stored_diag reads_diag tag_diag} {
    hawkeye_mailbox_cdc [format {*%s*endpoint*scan*request_bridge*|} $instance]
}
