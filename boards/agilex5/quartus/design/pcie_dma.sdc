# The IP declares its internal/core clocks. Our renamed top-level reference
# inputs are declared here. Frequencies follow the Modular BTS example;
# verify clock-generator settings on hardware.
create_clock -name clk_100m -period 10.000 [get_ports clk_100m]
create_clock -name pcie_refclk -period 10.000 [get_ports pcie_refclk]
# PERST enters hard circuitry with no fabric timing paths; no inert false path.
# The LED is an asynchronous human-visible indicator with no timing budget.
create_clock -name static_io -period 100.000
set_clock_latency -source 0 [get_clocks static_io]
set_output_delay -clock static_io -max 0 [get_ports led]
set_output_delay -clock static_io -min 0 [get_ports led]
set_false_path -to [get_ports led]
derive_clock_uncertainty

# Fabric configuration clock and GTS PLD clock are independent references.
# Crossings use synchronizers or the stable control-shadow request/ack bundle.
set app_clocks [get_clocks {*|p0_coreclkout_hip_pld_clk*}]
set cfg_clocks [get_clocks {clk_100m}]
if {[get_collection_size $app_clocks] == 0 || [get_collection_size $cfg_clocks] == 0} {
    error "DMA clock groups did not bind"
}
set bundle_src [get_registers {*u_application|bar|u_shadow|src_bundle*}]
set bundle_dst [get_registers {*u_application|bar|u_shadow|dst_bundle*}]
if {[get_collection_size $bundle_src] != 2 || [get_collection_size $bundle_dst] != 2} {
    error "Expected two PCIe command crossing register on each side"
}
set_data_delay -override -no_synchronizer -from $bundle_src -to $bundle_dst 2.000

# Invoke from the final SDC after generated clock definitions. Pass the fitted
# mailbox hierarchy prefix (through submit or complete), its live bit count,
# and a board-specific bound strictly shorter than one of either clock's cycles.
proc check_packet_mailbox_bits {path field registers bit_count} {
    set indexed [format {%s\[([0-9]+)\]($|~)} $field]
    set seen [dict create]
    foreach_in_collection reg $registers {
        set name [get_node_info -name $reg]
        if {![regexp $indexed $name match bit] || $bit >= $bit_count} {
            error "Unrecognized mailbox register $name for $path"
        }
        dict set seen $bit 1
    }
    for {set bit 0} {$bit < $bit_count} {incr bit} {
        if {![dict exists $seen $bit]} {error "Missing mailbox register $path $field bit $bit"}
    }
    # The Fitter can duplicate a register. Count the logical bits and include
    # every physical endpoint in both constraints below.
    if {[get_collection_size $registers] != $bit_count} {
        post_message -type info "Mailbox $path $field has $bit_count logical bits in [get_collection_size $registers] registers"
    }
}

proc constrain_packet_mailbox {path bit_count bound_ns} {
    set src [get_registers "${path}|src_payload*"]
    set dst [get_registers "${path}|dst_payload*"]
    check_packet_mailbox_bits $path src_payload $src $bit_count
    check_packet_mailbox_bits $path dst_payload $dst $bit_count
    set_net_delay -max $bound_ns -from $src -to $dst
    set_max_skew $bound_ns -from $src -to $dst
}

constrain_packet_mailbox {*u_application|bar|bytes|submit} 34 2.000
constrain_packet_mailbox {*u_application|bar|bytes|complete} 36 2.000

set memory_clocks [get_clocks {*u_bank2b*|emif_0_usr_clk}]
if {[get_collection_size $memory_clocks] != 1} {
    error "Expected one bank 2B EMIF user clock"
}
set_clock_groups -asynchronous -group $app_clocks -group $cfg_clocks -group $memory_clocks
# AR/AW use three Gray pointer bits, R/W use four, and B uses six.
# Each registered source is bounded only to the first receiving stage.
proc constrain_surface_axi_clock_bridge {bridge} {
    if {![regsub {\|(bridge|scratch_bridge)$} $bridge {} codec]} {
        error "Expected the codec AXI bridge hierarchy, got $bridge"
    }
    post_message -type info "Checking queued AXI bridge $bridge"
    foreach {channel pointer_width} {ar 3 aw 3 w 4 r 4 b 6} {
        set scope "${bridge}|${channel}|queue"
        foreach {source first} {w_gray wgray_r1 r_gray rgray_w1} {
            set origin [get_registers -nowarn "${scope}|${source}*"]
            set destination [get_registers -nowarn "${scope}|${first}*"]
            set origin_width [get_collection_size $origin]
            set destination_width [get_collection_size $destination]
            check_packet_mailbox_bits $scope $source $origin $pointer_width
            check_packet_mailbox_bits $scope $first $destination $pointer_width
            set_data_delay -override -no_synchronizer -from $origin -to $destination 5.0
            set_false_path -hold -from $origin -to $destination
            set_max_skew -from $origin -to $destination 2.5
            post_message -type info "Surface AXI $channel $source Gray pointer: $origin_width -> $destination_width"
        }
    }
    # The wrapper creates both resets from the same hard reset. Each local
    # release is clocked in its own FIFO domain and retains recovery/removal
    # timing at the FIFO clear pins. Do not cut those paths.
    foreach reset {rst_codec rst_memory} {
        set root "${codec}|${reset}|altera_reset_synchronizer_int_chain"
        set chain [get_registers -nowarn "${root}*"]
        set release [get_registers -nowarn "${root}_out*"]
        if {[get_collection_size $chain]<3 || [get_collection_size $release]<1} {
            error "Missing surface AXI FIFO synchronous release for $reset"
        }
        post_message -type info "Surface AXI FIFO $reset synchronous release bound"
    }
}

constrain_surface_axi_clock_bridge {*u_bank2b|codec|encode|bridge}
constrain_surface_axi_clock_bridge {*u_bank2b|codec|scratch_bridge}
constrain_packet_mailbox {*u_application|bar|external_backend.diagnostic|submit} 4 2.000
constrain_packet_mailbox {*u_application|bar|external_backend.diagnostic|complete} 32 2.000

set dma_submit {*u_application|dma|dma|crossing|submit}
set dma_src [get_registers "${dma_submit}|src_payload*"]
set dma_dst [get_registers "${dma_submit}|dst_payload*"]
if {[get_collection_size $dma_src] < 128 || [get_collection_size $dma_dst] < 128} {
    error "DMA submit payload did not bind to at least the 128-bit data path"
}
set_net_delay -max 2.000 -from $dma_src -to $dma_dst
set_max_skew 2.000 -from $dma_src -to $dma_dst
constrain_packet_mailbox {*u_application|dma|dma|crossing|complete} 129 2.000
constrain_packet_mailbox {*u_application|stage_registers|codec_stage|submit} 73 2.000
constrain_packet_mailbox {*u_application|stage_registers|codec_stage|complete} 25 2.000

# The release snapshot goes from the PLD D2H fence to the codec. The codec
# acknowledges only after the held DDR packet's lease has cleared.
constrain_packet_mailbox {*u_application|prores_result|leases|submit} 24 2.000
set release_ack_src [get_registers {*u_application|prores_result|leases|complete|src_payload*}]
set release_ack_dst [get_registers {*u_application|prores_result|leases|complete|dst_payload*}]
set release_ack_src_count [get_collection_size $release_ack_src]
set release_ack_dst_count [get_collection_size $release_ack_dst]
if {!$release_ack_src_count || !$release_ack_dst_count} {
    error "The scalar ProRes output-release acknowledgment matched $release_ack_src_count -> $release_ack_dst_count"
}
set_net_delay -max 2.000 -from $release_ack_src -to $release_ack_dst
post_message -type info "ProRes release acknowledgment bound $release_ack_src_count -> $release_ack_dst_count"

source [file join [file dirname [info script]] prores_backend_cdc.tcl]
# The board reset originates in the SDM. Keep the locally timed reset
# release paths and check every ProRes reset collection without a pin cut.
constrain_prores_backend {*u_bank2b|prores|codec} {}

proc constrain_dual_codec_scalar {name from_pattern to_pattern bound} {
    set from [get_registers -nowarn $from_pattern]
    set to [get_registers -nowarn $to_pattern]
    if {![get_collection_size $from] || ![get_collection_size $to]} {
        error "Dual codec CDC $name did not bind $from_pattern -> $to_pattern"
    }
    set_net_delay -max $bound -from $from -to $to
    post_message -type info "Dual codec CDC $name bound [get_collection_size $from] -> [get_collection_size $to]"
}

foreach {name source destination bound} {
    pld_to_codec_mode {*u_application|registers|dma_mode_requested*} {*u_bank2b|owner|dma_to_codec|sync_pipe[0]*} 2.0
    pld_to_emif_mode {*u_application|registers|dma_mode_requested*} {*u_bank2b|owner|dma_to_memory|sync_pipe[0]*} 2.0
    hevc_freeze_ack {*u_bank2b|codec|backend_quiesced*} {*u_bank2b|owner|hevc_completion_to_memory|sync_pipe[0]*} 5.0
    hevc_physical_grant {*u_bank2b|owner|hevc_ready_memory*} {*u_bank2b|owner|hevc_grant_to_codec|sync_pipe[0]*} 5.0
    select_legacy {*u_bank2b|owner|prefer_legacy*} {*u_bank2b|owner|prores_legacy|request_to_memory|sync_pipe[0]*} 5.0
    permit_prores {*u_bank2b|owner|prores_legacy|permit_in_memory*} {*u_bank2b|owner|prores_legacy|permit_to_codec|sync_pipe[0]*} 5.0
    prores_resumed {*u_bank2b|owner|prores_legacy|codec_resumed*} {*u_bank2b|owner|prores_legacy|resume_to_memory|sync_pipe[0]*} 5.0
    prores_freeze_ack {*u_bank2b|owner|prores_legacy|codec_frozen_idle*} {*u_bank2b|owner|prores_legacy|freeze_to_memory|sync_pipe[0]*} 5.0
} {
    constrain_dual_codec_scalar $name $source $destination $bound
}
