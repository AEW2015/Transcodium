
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
