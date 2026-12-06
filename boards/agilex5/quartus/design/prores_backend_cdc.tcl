# Bounds and exact scopes for the tested codec/DDR fabric. The caller declares
# the independent codec and DDR clocks before invoking this procedure.
proc prores_cdc_count {label nodes expected {allow_duplicates 0}} {
    set actual [get_collection_size $nodes]
    if {$actual < $expected || (!$allow_duplicates && $actual != $expected)} {
        error "ProRes CDC $label matched $actual nodes, expected $expected"
    }
    post_message -type info "ProRes CDC $label bound $actual nodes"
    return $nodes
}

proc prores_cdc_bits {path field width} {
    set nodes [get_registers -nowarn "$path|$field*"]
    set keyed [dict create]
    set pattern [format {%s\[([0-9]+)\]($|~)} $field]
    foreach_in_collection node $nodes {
        set name [get_node_info -name $node]
        if {![regexp $pattern $name raw bit] || $bit >= $width} {
            error "Unexpected bundled register $name in $path $field"
        }
        dict set keyed $bit 1
    }
    if {[dict size $keyed] == 0} {error "Missing live bundled registers in $path $field"}
    return [list $nodes [lsort -integer [dict keys $keyed]]]
}

proc prores_cdc_gray {path width} {
    foreach {launch sync} {w_gray wgray_r1 r_gray rgray_w1} {
        lassign [prores_cdc_bits $path $launch $width] sources source_bits
        lassign [prores_cdc_bits $path $sync $width] destinations destination_bits
        if {[llength $source_bits] != $width || $source_bits ne $destination_bits} {
            error "ProRes CDC incomplete Gray bundle $path $source_bits -> $destination_bits"
        }
        # The shortest source period is 5 ns. Bound the launch-to-first-stage
        # propagation to one fast period and bus skew to half a fast period.
        set_data_delay -override -no_synchronizer -from $sources -to $destinations 5.0
        set_false_path -hold -from $sources -to $destinations
        set_max_skew -from $sources -to $destinations 2.5
        post_message -type info "ProRes CDC Gray $path $launch -> $sync, $width bits"
    }
}

proc prores_cdc_scalar {path source destination} {
    set from [prores_cdc_count "$path $source" [get_registers -nowarn $source] 1 1]
    set to [prores_cdc_count "$path $destination" [get_registers -nowarn $destination] 1 1]
    set_net_delay -max 5.0 -from $from -to $to
}

proc prores_cdc_mailbox {path submit_width complete_width} {
    foreach {leg width} [list submit $submit_width complete $complete_width] {
        set bundle "$path|$leg"
        lassign [prores_cdc_bits $bundle src_payload $width] sources source_bits
        lassign [prores_cdc_bits $bundle dst_payload $width] destinations destination_bits
        if {[llength $source_bits] != $width || $source_bits ne $destination_bits} {
            error "ProRes CDC incomplete held bundle $bundle $source_bits -> $destination_bits"
        }
        # Data stays stable through a 3-stage toggle synchronizer and remains
        # held until the destination consumes the snapshot and acknowledges.
        set_net_delay -max 5.0 -from $sources -to $destinations
        set_max_skew 2.5 -from $sources -to $destinations
        post_message -type info "ProRes CDC payload $bundle binds all $width bits"
        foreach {src receiver} {request req_receiver acknowledge ack_receiver} {
            prores_cdc_scalar "$bundle $receiver" "$bundle|$src" [format {%s|%s|sync_pipe[0]*} $bundle $receiver]
        }
    }
    prores_cdc_scalar "$path host start" [format {%s|host_reset_pipe[2]*} $path] \
        [format {%s|host_up_receiver|sync_pipe[0]*} $path]
    prores_cdc_scalar "$path DDR start" [format {%s|codec_reset_pipe[2]*} $path] \
        [format {%s|codec_up_receiver|sync_pipe[0]*} $path]
}

proc constrain_prores_backend {root reset_port} {
    set av1 "$root|source"
    set scale "$av1|source"
    foreach {channel bits} {ar 3 aw 3 w 4 r 4 b 6} {
        prores_cdc_gray "$scale|bridge|$channel|queue" $bits
    }
    foreach {channel bits} {aw 3 w 4 b 6} {
        prores_cdc_gray "$root|${channel}_queue|queue" $bits
    }
    prores_cdc_gray "$av1|pixels" 9
    prores_cdc_mailbox "$scale|scaler_mailbox" 33 42
    prores_cdc_mailbox "$av1|reader_mailbox" 131 63

    foreach {label from to} [list \
        egress_fault "$root|invalid_b" "$root|bus_fault_sync|din_s1*" \
        egress_ready "$root|memory_qualified" "$root|ready_sync|din_s1*" \
        reader_fault "$av1|port_fault" "$av1|read_id_sync|din_s1*" \
        scaler_ready "$scale|ready_memory_qualified" "$scale|cal_sync|din_s1*" \
        arbiter_fault "$scale|bus|fault_latched*" "$scale|fault_sync|din_s1*"] {
        prores_cdc_scalar $label $from $to
    }

    # Treat only the incoming common asynchronous assertion as exempt.
    # The domain-local release fans out to asynchronous clear internally and
    # those recovery/removal paths remain in TimeQuest.
    foreach scope [list $root $av1 $scale] {
        foreach suffix {rst_codec rst_memory} {
            set reset_path "$scope|$suffix|altera_reset_synchronizer_int_chain"
            set stages [prores_cdc_count $reset_path [get_registers -nowarn "${reset_path}*"] 3 1]
            if {$reset_port ne {}} {set_false_path -from $reset_port -to $stages}
        }
    }
    foreach box [list "$scale|scaler_mailbox" "$av1|reader_mailbox"] {
        foreach suffix {host_reset_pipe codec_reset_pipe} {
            set reset_path "$box|$suffix"
            set stages [prores_cdc_count $reset_path [get_registers -nowarn "${reset_path}*"] 3 1]
            if {$reset_port ne {}} {set_false_path -from $reset_port -to $stages}
        }
    }
}
