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


# Discover actual FIFO and handshake paths, then validate that every
# timing collection contains exactly the discovered vector bits.
proc hawkeye_payload_collection {instance role expected} {
    # TimeQuest-style matching treats the discovered bus indices as literal.
    set matches [get_registers -no_duplicates -nowarn $expected]
    set actual {}
    foreach_in_collection node $matches {
        lappend actual [get_node_info -name $node]
    }
    if {[lsort $actual] ne [lsort $expected]} {
        error "HawkEye payload DMA CDC collection mismatch for $instance $role"
    }
    # Include fitter-generated physical copies of the verified logical nodes.
    return [get_registers -nowarn $expected]
}

proc hawkeye_payload_cdc {scope launch capture period floor} {
    set endpoints [get_registers -no_duplicates -nowarn [list "payload_dma|*|${launch}*" "payload_dma|*|${capture}*"]]
    set names [format {^(payload_dma\|.+[|.]%s)\|(%s|%s)\[[0-9]+\]$} $scope $launch $capture]
    set groups {}
    foreach_in_collection endpoint $endpoints {
        set name [get_node_info -name $endpoint]
        if {[regexp $names $name -> instance role]} {
            set roles {}
            if {[dict exists $groups $instance]} {set roles [dict get $groups $instance]}
            dict lappend roles $role $name
            dict set groups $instance $roles
        }
    }
    set bound 0
    foreach instance [lsort [dict keys $groups]] {
        if {![dict exists $groups $instance $launch] || ![dict exists $groups $instance $capture]} {
            post_message -type critical_warning "HawkEye payload DMA CDC missing $launch or $capture in $instance"
            continue
        }
        set src [hawkeye_payload_collection $instance $launch [dict get $groups $instance $launch]]
        set dst [hawkeye_payload_collection $instance $capture [dict get $groups $instance $capture]]
        set from_count [get_collection_size $src]
        set to_count [get_collection_size $dst]
        set_net_delay -from $src -to $dst -max -get_value_from_clock_period $period -value_multiplier 0.8
        set_max_skew -from $src -to $dst -get_skew_value_from_clock_period $period -skew_value_multiplier 0.8
        post_message -type info "HawkEye payload DMA CDC bound $instance $launch to $capture ($from_count/$to_count)"
        incr bound
    }
    if {$bound < $floor} {
        post_message -type critical_warning "HawkEye payload DMA CDC expected $floor paths for $scope $launch to $capture, found $bound"
    }
}

# One stream is required by this flat candidate. An inactive second bank
# can be pruned by synthesis, so constrain additional matches when present.
foreach {source target} {w_gray wgray_r1 r_gray rgray_w1} {
    hawkeye_payload_cdc {writes} $source $target src_clock_period 1
    hawkeye_payload_cdc {fences} $source $target src_clock_period 1
    hawkeye_payload_cdc {addresses} $source $target src_clock_period 1
    hawkeye_payload_cdc {responses} $source $target src_clock_period 1
}
foreach {source target} {request_hold target_request response_hold source_response} {
    hawkeye_payload_cdc {crossing} $source $target dst_clock_period 2
}
