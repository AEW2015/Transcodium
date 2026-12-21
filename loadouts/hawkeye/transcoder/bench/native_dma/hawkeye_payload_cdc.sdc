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
}
foreach {source target} {request_hold target_request response_hold source_response} {
    hawkeye_payload_cdc {ownership_cdc} $source $target dst_clock_period 1
    hawkeye_payload_cdc {read_cdc} $source $target dst_clock_period 1
}
