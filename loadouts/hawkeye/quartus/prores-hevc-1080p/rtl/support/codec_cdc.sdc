# Load after the shell and EMIF clock constraints. Apply each bound within one
# FIFO or mailbox so unrelated buses never share a skew group.
proc hawkeye_codec_cdc {launch_name capture_name period} {
    set endpoints [get_registers -nowarn [list "codec_region|*|${launch_name}*" "codec_region|*|${capture_name}*"]]
    set names [format {^(codec_region\|.+)\|(%s|%s)\[[0-9]+\]$} $launch_name $capture_name]
    set instances {}
    foreach_in_collection endpoint $endpoints {
        set path [get_node_info -name $endpoint]
        if {[regexp $names $path -> instance]} { dict set instances $instance 1 }
    }

    set applied 0
    foreach instance [lsort [dict keys $instances]] {
        set prefix [regsub -all {[][\\*?]} $instance {\\&}]
        set launch [get_registers -nowarn [format {%s|%s*} $prefix $launch_name]]
        set capture [get_registers -nowarn [format {%s|%s*} $prefix $capture_name]]
        set launches [get_collection_size $launch]
        set captures [get_collection_size $capture]
        if {$launches == 0 || $captures == 0 || $launches != $captures} {
            post_message -type critical_warning \
                "Codec CDC endpoint mismatch for $instance $launch_name ($launches) to $capture_name ($captures)"
            if {$launches == 0 || $captures == 0} { continue }
        }
        set_net_delay -from $launch -to $capture -max -get_value_from_clock_period $period -value_multiplier 0.8
        set_max_skew -from $launch -to $capture -get_skew_value_from_clock_period $period -skew_value_multiplier 0.8
        post_message -type info "Codec CDC bound $instance $launch_name ($launches) to $capture_name ($captures)"
        incr applied
    }
    return $applied
}

# A Gray pointer advances at most once per launch clock. Keep it coherent
# at the first destination stage within that source interval.
set hawkeye_codec_cdc_applied [hawkeye_codec_cdc w_gray wgray_r1 src_clock_period]
incr hawkeye_codec_cdc_applied [hawkeye_codec_cdc r_gray rgray_w1 src_clock_period]

# The packet handshake keeps payload stable until acknowledgment. One
# destination period gives the payload margin before the synchronized toggle.
incr hawkeye_codec_cdc_applied [hawkeye_codec_cdc src_payload dst_payload dst_clock_period]
if {$hawkeye_codec_cdc_applied == 0} {
    post_message -type critical_warning "No codec FIFO or mailbox CDC constraints bound in codec_region"
}
unset hawkeye_codec_cdc_applied
