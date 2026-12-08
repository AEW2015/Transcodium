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

# The host/PR mailbox uses a two-flop toggle receiver in each direction.
# Cut only paths to the first sampling flop, including fitter duplicates.
foreach direction {request response} {
    set prefix {pr_avalon|clock_crossing|}
    set launch [get_registers -nowarn [format {%s%s_toggle*} $prefix $direction]]
    set candidates [get_registers -nowarn [format {%s%s_sync*} $prefix $direction]]
    set capture [format {%s%s_sync[0]} $prefix $direction]
    set applied 0
    if {[get_collection_size $launch] != 0} {
        foreach_in_collection endpoint $candidates {
            set name [get_node_info -name $endpoint]
            if {$name eq $capture || [string first "$capture~DUPLICATE" $name] == 0} {
                set_false_path -from $launch -to $endpoint
                incr applied
            }
        }
    }
    if {$applied == 0} {
        post_message -type critical_warning "PR toggle CDC collection missing: $direction"
    }
}
hawkeye_mailbox_cdc {*pr_avalon*clock_crossing*|}

# The two PR-clock toggle stages precede the enabled payload capture.
# Relax setup by one destination period while retaining baseline hold and
# the bounded bundle routing delay and skew above.
set pr_payload_src [get_registers -nowarn {pr_avalon|clock_crossing|request_hold*}]
set pr_payload_dst [get_registers -nowarn {pr_avalon|clock_crossing|target_request*}]
if {[get_collection_size $pr_payload_src] > 0 && [get_collection_size $pr_payload_dst] > 0} {
    set_multicycle_path -setup -end -from $pr_payload_src -to $pr_payload_dst 2
    set_multicycle_path -hold -end -from $pr_payload_src -to $pr_payload_dst 1
    post_message -type info "PR request payload multicycle bound [get_collection_size $pr_payload_src]/[get_collection_size $pr_payload_dst]"
} else {
    post_message -type critical_warning "PR request payload multicycle endpoints are missing"
}
