# Join the selected codec and common PCIe transport to the Vivado board preset.
set prores [expr {$profile eq "prores"}]
set striped_pairs [expr {$variant in {prores-stripe-dual-striped prores-stripe-four}}]
set dual [expr {$striped_pairs || $variant in {prores-stripe-dual prores-stripe-dual-dma}}]
set replay [expr {$variant in {av1-replay av1-replay-dma4}}]
set fixed_av1 [expr {$variant in {prores-av1-fixed prores-av1-full}}]
set quality_diag [expr {$variant eq "prores-quality-diag"}]
set avc_viewport [expr {$variant eq "prores-avc-pcm-viewport"}]
set avc_full [expr {$variant eq "prores-avc-full-intra"}]
set pcm_full [expr {$variant in {prores-avc-full-pcm prores-hevc-full-pcm prores-hevc-full-pcm-wide}}]
set pcm_result_pair [expr {$variant eq "prores-hevc-full-pcm-wide"}]
set picture_fence [expr {$avc_full || $pcm_full}]
set hevc_viewport [expr {$variant eq "prores-hevc-main-viewport"}]
set local_viewport [expr {$avc_viewport || $hevc_viewport}]
set wide [expr {$dual || $variant eq "prores-stripe-wide" || $replay || $quality_diag || $fixed_av1 || $local_viewport || $picture_fence}]
set stripe [expr {!$fixed_av1 && !$local_viewport && !$picture_fence && ($wide || $variant in {prores-stripe prores-stripe3})}]
set codec_local [expr {$stripe || $local_viewport}]
set rtl [file join $platform .. rtl]
set codec_mhz [expr {($hevc_viewport || $picture_fence) ? 187.5 : 200}]
set parallel_tiles 0
set window_memory 0
set packed_rows 0
set dual_source 0
set inter_planes 0
set entropy_fast_path 0
set entropy_commit_retire 0
set reuse_sign_records 0
set retime_prores_word 0
set tile_address_width 16
set coeff_block_slots 2
set rtl_sources [concat [glob $rtl/common/*.sv] [glob $rtl/$profile/*.sv]]
if {$variant eq "prores-av1-full"} {
    foreach {variable option} {codec_mhz SCU200_AV1_FULL_CODEC_MHZ parallel_tiles SCU200_AV1_PARALLEL_TILES
                               window_memory SCU200_AV1_WINDOW_MEMORY packed_rows SCU200_AV1_PACKED_ROWS
                               dual_source SCU200_AV1_DUAL_SOURCE tile_address_width SCU200_AV1_TILE_ADDRESS_WIDTH
                               inter_planes SCU200_AV1_OVERLAP_INTER_PLANES entropy_fast_path SCU200_AV1_ENTROPY_FAST_PATH
                               entropy_commit_retire SCU200_AV1_ENTROPY_COMMIT_RETIRE
                               reuse_sign_records SCU200_AV1_SIGN_RECORD_REUSE
                               retime_prores_word SCU200_AV1_RETIME_PRORES_WORD
                               coeff_block_slots SCU200_AV1_COEFF_BLOCK_SLOTS} {
        if {[info exists ::env($option)]} {set $variable $::env($option)}
    }
    if {$codec_mhz ni {175 187.5 200}} {error "Expected a 175, 187.5, or 200 MHz AV1 codec clock"}
    if {$parallel_tiles ni {0 1} || $window_memory ni {0 1} || $packed_rows ni {0 1} || $dual_source ni {0 1} ||
        $tile_address_width ni {16 17} || $inter_planes ni {0 1} || $entropy_fast_path ni {0 1} ||
        $entropy_commit_retire ni {0 1} || $reuse_sign_records ni {0 1} || $retime_prores_word ni {0 1} ||
        ($packed_rows && !$window_memory) ||
        ($dual_source && !$packed_rows) || ($inter_planes && (!$parallel_tiles || !$packed_rows)) ||
        $coeff_block_slots ni {2 8} || ($coeff_block_slots == 8 && !$parallel_tiles)} {
        error "Invalid fixed AV1 backend options"
    }
}
set codec_hz [expr {round($codec_mhz * 1000000)}]
if {$codec_hz != 200000000} {
    # The RTL module reference exposes a declared input frequency to the BD.
    set original $rtl/common/codec_clock_bridge.sv
    set input [open $original]
    set bridge_rtl [read $input]
    close $input
    if {[regsub {FREQ_HZ 200000000} $bridge_rtl "FREQ_HZ $codec_hz" bridge_rtl] != 1} {
        error "Expected the codec clock declaration in the RTL bridge"
    }
    set staged $outputs/codec_clock_bridge.sv
    set output [open $staged w]
    puts -nonewline $output $bridge_rtl
    close $output
    set index [lsearch -glob $rtl_sources */codec_clock_bridge.sv]
    if {$index < 0} {error "The original codec clock bridge was not in the source list"}
    set rtl_sources [lreplace $rtl_sources $index $index $staged]
}
add_files $rtl_sources
if {$fixed_av1} {
    add_files [list /av1-fixed/generated_dct.sv /av1-fixed/fixed-cdfs.hex]
    set_property FILE_TYPE {Memory Initialization Files} [get_files /av1-fixed/fixed-cdfs.hex]
}
if {$variant eq "avc-selftest"} {
    add_files [list $rtl/avc/avc_pcm.sv $rtl/avc/avc_pcm_selftest.sv]
}
if {$avc_viewport} {
    add_files [list $rtl/avc/avc_viewport_profile.sv $rtl/avc/avc_pcm.sv $rtl/avc/avc_pcm_viewport.sv]
}
if {$avc_full} {
    set encoder $rtl/avc
    add_files [list $encoder/avc_cavlc_tables.sv $encoder/cavlc_residual4x4.sv $encoder/avc_annexb_nal.sv \
        $encoder/avc_intra_qp26.sv $encoder/avc_intra_slice_pack.sv $encoder/avc_prepared_row_cache.sv \
        $encoder/avc_prepared_full_intra.sv $encoder/avc_prepared_row_refill_axi.sv]
}
if {$pcm_full} {
    add_files [list $rtl/avc/avc_prepared_row_cache.sv $rtl/avc/avc_prepared_row_refill_axi.sv]
    if {$variant eq "prores-avc-full-pcm"} {
        add_files [list $rtl/avc/avc_pcm.sv $rtl/avc/avc_pcm_full_encode.sv]
        set full_pcm_ref prores_avc_full_pcm_axi
    } else {
        set full_pcm_ref prores_hevc_full_pcm_axi
        set generated $outputs/${full_pcm_ref}.sv
        if {$pcm_result_pair} {
            set full_pcm_ref prores_hevc_full_pcm_wide_axi
            set generated $outputs/${full_pcm_ref}.sv
            exec python3 $platform/generate_hevc_pcm_wrapper.py $generated --wide
            add_files [list $generated $rtl/hevc_encode/hevc_pcm_full_encode_wide.sv]
        } else {
            exec python3 $platform/generate_hevc_pcm_wrapper.py $generated
            add_files [list $generated $rtl/hevc_encode/hevc_pcm_full_encode.sv]
        }
    }
}
if {$hevc_viewport} {
    set encode $rtl/hevc_encode
    add_files [list $encode/hevc_cabac_writer.sv $encode/hevc_main_viewport_writer.sv \
        $encode/hevc_main_viewport.sv $encode/hevc_main_viewport_capture.sv $encode/prores_hevc_main_dma.sv]
}
set_property BOARD_PART xilinx.com:scu200_p:part0:1.1 [current_project]
set_property XPM_LIBRARIES {XPM_CDC XPM_MEMORY XPM_FIFO} [current_project]
update_compile_order -fileset sources_1

source $outputs/../preset/build/block-design.tcl
current_bd_design microblaze_v_preset
set mover [create_bd_cell -type module -reference pcie_queued_codec_transport user_application]
if {$hevc_viewport || $picture_fence} {set_property CONFIG.RX_FILL_SKID 1 $mover}
if {$picture_fence} {set_property CONFIG.RETURN_RESULT_FENCE 1 $mover}
if {$variant eq "avc-selftest"} {
    set_property CONFIG.AVC_SELFTEST 1 $mover
}
if {$prores} {
    set_property -dict [list CONFIG.INPUT_BASE 2147483648 CONFIG.INPUT_CAPACITY_BEATS 131072 \
        CONFIG.INPUT_SLOT_STRIDE 4194304 CONFIG.RESULT_BASE 2155872256 CONFIG.CAPACITY_BEATS 6144 \
        CONFIG.SLOT_STRIDE 262144 CONFIG.INPUT_FOURCC 1718641513 CONFIG.INPUT_WRITE_BURST_BEATS 4] $mover
    if {$codec_local || $fixed_av1 || $picture_fence || $variant eq "prores-reread16"} {
        set_property CONFIG.INPUT_READ_BURST_BEATS 16 $mover
    }
}
if {$pcm_full} {
    set_property -dict {CONFIG.CAPACITY_BEATS 131072 CONFIG.SLOT_STRIDE 4194304 CONFIG.RESULT_READ_BURST_BEATS 16} $mover
}
if {$wide} {
    set_property -dict {CONFIG.INPUT_WIDTH 288 CONFIG.MAX_RX_REQUEST 128} $mover
}
if {$replay} {
    set_property CONFIG.INPUT_FOURCC 829584993 $mover
}
if {$quality_diag} {
    set_property CONFIG.INPUT_FOURCC [expr {0x31647170}] $mover
}
if {$fixed_av1} {
    set_property CONFIG.INPUT_FOURCC [expr {0x31613470}] $mover
}
if {$striped_pairs || $fixed_av1 || $local_viewport || $picture_fence || $variant in {av1-replay-dma4 prores-quality-diag prores-stripe-dual-dma}} {
    set credits [expr {$variant eq "prores-stripe-dual-dma" ? 8 : 4}]
    set_property -dict [list CONFIG.READ_WINDOW $credits CONFIG.INPUT_WRITE_BURST_BEATS 16] $mover
}
set video [get_bd_intf_pins -quiet $mover/M_AXI]
if {[llength $video] != 1} {error "User application M_AXI interface was not inferred"}
set smart [get_bd_cells axi_smc]
set existing [get_property CONFIG.NUM_SI $smart]
set memory_clocks [expr {$codec_local ? 2 : 3}]
set_property -dict [list CONFIG.NUM_SI [expr {$existing + $memory_clocks - 1}] \
    CONFIG.NUM_CLKS $memory_clocks] $smart
set extra [format {axi_smc/S%02d_AXI} $existing]
connect_bd_intf_net $video [get_bd_intf_pins $extra]
set clock_wizard [get_bd_cells clk_wiz_1]
set video_reset [create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 rst_video]
connect_bd_net -net clk_wiz_1_locked [get_bd_pins rst_video/dcm_locked]
connect_bd_net -net resetn_1 [get_bd_pins rst_video/ext_reset_in]
connect_bd_net [get_bd_pins rst_video/peripheral_reset] [get_bd_pins $mover/reset]
set user_clock [create_bd_port -dir I -type clk pcie_user_clk]
set_property CONFIG.FREQ_HZ 250000000 $user_clock
connect_bd_net $user_clock [get_bd_pins $mover/clk] [get_bd_pins axi_smc/aclk1] \
    [get_bd_pins rst_video/slowest_sync_clk]
foreach {port direction pin} {
    pcie_recovery_request I recovery_request
    pcie_requester_link_reset I requester_link_reset
    pcie_recovery_ack O recovery_ack
} {
    connect_bd_net [create_bd_port -dir $direction $port] [get_bd_pins $mover/$pin]
}
set_property -dict [list CONFIG.CLKOUT2_USED true CONFIG.CLKOUT2_REQUESTED_OUT_FREQ $codec_mhz] $clock_wizard
set cdc [create_bd_cell -type module -reference codec_clock_bridge codec_cdc]
if {$picture_fence} {set_property CONFIG.RETURN_RESULT_FENCE 1 $cdc}
if {$pcm_result_pair} {
    set_property CONFIG.RESULT_WIDTH 17 $cdc
    set_property CONFIG.RESULT_WIDTH 17 $mover
}
if {$local_viewport} {
    set_property CONFIG.WAIT_MEMORY_DRAIN 0 $cdc
}
if {$wide} {
    set_property CONFIG.INPUT_WIDTH 288 $cdc
    if {$replay} {
        set codec_ref av1_backend_replay
    } elseif {$fixed_av1} {
        set codec_ref prores_av1_fixed_axi
    } elseif {$avc_viewport} {
        set codec_ref prores_avc_pcm_dma
    } elseif {$avc_full} {
        set codec_ref prores_avc_full_intra_axi
    } elseif {$pcm_full} {
        set codec_ref $full_pcm_ref
    } elseif {$hevc_viewport} {
        set codec_ref prores_hevc_main_dma
    } elseif {$quality_diag} {
        set codec_ref prores_quality_diagnostic
    } elseif {$striped_pairs} {
        set codec_ref prores_transcode_stripe_striped
    } else {
        set codec_ref [expr {$dual ?
            "prores_transcode_stripe_interleaved" : "prores_transcode_stripe_packed"}]
    }
    set codec [create_bd_cell -type module -reference $codec_ref uhd_transcode]
} elseif {$stripe} {
    set codec [create_bd_cell -type module -reference prores_transcode_stripe uhd_transcode]
    if {$variant eq "prores-stripe3"} {set_property CONFIG.DECODER_LANES 3 $codec}
} elseif {$prores} {
    set codec [create_bd_cell -type module -reference prores_transcode_axi uhd_transcode]
    set_property -dict [list CONFIG.FRAME_BASE 2214592512 CONFIG.READ_BURST_BEATS 32 \
        CONFIG.WRITE_GATHER_LINES 16 CONFIG.DECODER_LANES 2] $codec
} else {
    set codec [create_bd_cell -type module -reference hevc_natural_scale_encode_axi uhd_transcode]
    set_property -dict [list CONFIG.FRAME_BASE 2214592512 CONFIG.READ_BURST_BEATS 32] $codec
}
if {$variant eq "prores-stripe-dual-dma"} {
    set_property CONFIG.PAIR_BATCHES 1 $codec
}
if {$variant eq "prores-stripe-four"} {
    set_property CONFIG.REFERENCE_CONTEXTS 2 $codec
}
if {$variant eq "prores-av1-full"} {
    set_property -dict [list CONFIG.FULL_PICTURE 1 CONFIG.PARALLEL_TILES $parallel_tiles \
        CONFIG.WINDOW_MEMORY $window_memory CONFIG.PACKED_ROWS $packed_rows CONFIG.DUAL_SOURCE $dual_source \
        CONFIG.FULL_TILE_ADDRESS_WIDTH $tile_address_width CONFIG.OVERLAP_INTER_PLANES $inter_planes \
        CONFIG.NO_FLUSH_FAST_PATH $entropy_fast_path CONFIG.RETIRE_NO_FLUSH_AT_COMMIT $entropy_commit_retire \
        CONFIG.REUSE_BASE_SIGN_RECORD $reuse_sign_records CONFIG.RETIME_WORD_DECODER $retime_prores_word \
        CONFIG.COEFF_BLOCK_SLOTS $coeff_block_slots] $codec
    puts "AV1_BACKEND_CONFIGURATION parallel_tiles=$parallel_tiles window_memory=$window_memory packed_rows=$packed_rows dual_source=$dual_source inter_plane_overlap=$inter_planes full_tile_address_width=$tile_address_width no_flush_fast_path=$entropy_fast_path retire_no_flush_at_commit=$entropy_commit_retire reuse_base_sign_record=$reuse_sign_records retime_prores_word=$retime_prores_word"
    puts "AV1_COEFFICIENT_QUEUE_CONFIGURATION slots=$coeff_block_slots"
}
set codec_reset [create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 rst_codec]
connect_bd_net [get_bd_pins clk_wiz_1/clk_out2] [get_bd_pins $cdc/codec_clk] \
    [get_bd_pins $codec/clk] [get_bd_pins $codec_reset/slowest_sync_clk]
connect_bd_net -net clk_wiz_1_locked [get_bd_pins $codec_reset/dcm_locked]
connect_bd_net -net resetn_1 [get_bd_pins $codec_reset/ext_reset_in]
connect_bd_net [get_bd_pins $codec_reset/peripheral_reset] [get_bd_pins $cdc/codec_clock_reset]
set memory_masters [list $mover]
if {$codec_local} {
    connect_bd_net [get_bd_pins $cdc/codec_reset] [get_bd_pins $codec/reset]
    connect_bd_net [get_bd_pins $codec/stream_error] [get_bd_pins $cdc/codec_error]
} else {
    set_property CONFIG.WAIT_MEMORY_DRAIN 1 $cdc
    set frames [get_bd_intf_pins $codec/M_AXI]
    set frame_port [format {axi_smc/S%02d_AXI} [expr {$existing + 1}]]
    connect_bd_intf_net $frames [get_bd_intf_pins $frame_port]
    connect_bd_net [get_bd_pins clk_wiz_1/clk_out2] [get_bd_pins axi_smc/aclk2]
    connect_bd_net [get_bd_pins $cdc/codec_reset] [get_bd_pins $codec/soft_reset]
    connect_bd_net [get_bd_pins $codec/soft_reset_done] [get_bd_pins $cdc/codec_memory_drained]
    connect_bd_net [get_bd_pins $codec_reset/peripheral_reset] [get_bd_pins $codec/reset]
    connect_bd_net [get_bd_pins $codec/error] [get_bd_pins $cdc/codec_error]
    lappend memory_masters $codec
}
connect_bd_net $user_clock [get_bd_pins $cdc/pcie_clk]
connect_bd_net [get_bd_pins rst_video/peripheral_reset] [get_bd_pins $cdc/pcie_reset]
foreach {pin crossing} {
    codec_reset pcie_flush codec_error pcie_codec_error codec_link_ready pcie_online
    hevc_valid pcie_hevc_valid hevc_ready pcie_hevc_ready hevc_data pcie_hevc_data hevc_last pcie_hevc_last
    av1_valid pcie_av1_valid av1_ready pcie_av1_ready av1_data pcie_av1_data av1_last pcie_av1_last
    av1_keyframe pcie_av1_keyframe
} {
    connect_bd_net [get_bd_pins $mover/$pin] [get_bd_pins $cdc/$crossing]
}
foreach {pin crossing} {
    in_valid codec_hevc_valid in_ready codec_hevc_ready in_data codec_hevc_data in_last codec_hevc_last
    byte_valid codec_av1_valid byte_ready codec_av1_ready byte_data codec_av1_data byte_last codec_av1_last
    keyframe codec_av1_keyframe
} {
    connect_bd_net [get_bd_pins $codec/$pin] [get_bd_pins $cdc/$crossing]
}
if {$picture_fence} {
    foreach field {valid good ready} {
        connect_bd_net [get_bd_pins $mover/codec_fence_$field] [get_bd_pins $cdc/pcie_fence_$field]
        connect_bd_net [get_bd_pins $codec/output_fence_$field] [get_bd_pins $cdc/codec_fence_$field]
    }
} else {
    set unused_fence [create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant codec_fence_disabled]
    set_property CONFIG.CONST_VAL 0 $unused_fence
    connect_bd_net [get_bd_pins $unused_fence/dout] [get_bd_pins $mover/codec_fence_ready] \
        [get_bd_pins $cdc/pcie_fence_valid] [get_bd_pins $cdc/pcie_fence_good] [get_bd_pins $cdc/codec_fence_ready]
}
set independent [create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant codec_requires_idr]
set_property CONFIG.CONST_VAL 1 $independent
connect_bd_net [get_bd_pins $independent/dout] [get_bd_pins $mover/codec_needs_independent]
if {$codec_local} {
    connect_bd_net [get_bd_pins $independent/dout] [get_bd_pins $cdc/codec_memory_drained]
}

set calibration [create_bd_cell -type module -reference lpddr_calibration_gate lpddr_ready]
set host_bme [create_bd_port -dir I bme]
connect_bd_net $host_bme [get_bd_pins $calibration/host_bme] [get_bd_pins $mover/bme]
connect_bd_net $user_clock [get_bd_pins $calibration/pcie_clk]
connect_bd_net [get_bd_pins rst_video/peripheral_reset] [get_bd_pins $calibration/pcie_reset]
connect_bd_net [get_bd_pins lpddrmc_0/cal_done] [get_bd_pins $calibration/cal_done_async]
connect_bd_net [get_bd_pins $calibration/command_enable] [get_bd_pins $mover/memory_ready]

foreach pin {cq_data cq_user cq_keep cq_last cq_valid cq_ready
             cc_data cc_user cc_keep cc_last cc_valid cc_ready
             rq_data rq_user rq_keep rq_last rq_valid rq_ready rc_data rc_user rc_valid} {
    set module_pin [get_bd_pins $mover/$pin]
    make_bd_pins_external $module_pin
    set external [get_bd_ports -of_objects [get_bd_nets -of_objects $module_pin]]
    if {[llength $external] != 1} {error "Expected one external port for $module_pin"}
    set_property NAME $pin $external
}
foreach n {0 1} {
    set seg [get_bd_addr_segs lpddrmc_0/LPDDRMC_S${n}_AXI/LPDDRMC_ADDRESS_BLOCK]
    foreach cell $memory_masters {
        assign_bd_address -offset [format "0x%X" [expr {0x80000000 + $n * 0x40000000}]] \
            -range 0x40000000 -target_address_space [get_bd_addr_spaces $cell/M_AXI] $seg
    }
}
validate_bd_design
if {$pcm_full} {
    foreach {property expected} {
        CAPACITY_BEATS 131072 SLOT_STRIDE 4194304 RESULT_READ_BURST_BEATS 16 READ_WINDOW 4
    } {
        set actual [get_property CONFIG.$property $mover]
        if {[regexp {^"([01]+)"$} $actual -> bits]} {scan $bits %b actual}
        if {$actual != $expected} {error "Unexpected full-picture PCM $property: $actual"}
    }
    if {[get_property CONFIG.FREQ_HZ $frames] != 187500000} {error "Unexpected full-picture PCM AXI clock"}
    puts "SCU200_FULL_PCM_WIRING_PASS $variant"
}
if {[get_property CONFIG.NUM_CLKS $smart] != $memory_clocks ||
    (!$codec_local && ([get_property CONFIG.DATA_WIDTH $frames] != 256 ||
                  [get_property CONFIG.FREQ_HZ $frames] != $codec_hz ||
                  ($window_memory && [get_property CONFIG.NUM_READ_OUTSTANDING $frames] != 4))) ||
    [get_property CONFIG.FREQ_HZ $video] != 250000000} {
    error "Unexpected PCIe or codec AXI wiring"
}
if {$local_viewport} {
    set viewport_codec [expr {$hevc_viewport ? "HEVC" : "AVC"}]
    foreach {property expected} {
        INPUT_FOURCC 1718641513 INPUT_WIDTH 288 INPUT_CAPACITY_BEATS 131072 INPUT_SLOT_STRIDE 4194304
        CAPACITY_BEATS 6144 SLOT_STRIDE 262144 READ_WINDOW 4
        INPUT_READ_BURST_BEATS 16 INPUT_WRITE_BURST_BEATS 16
    } {
        set actual [get_property CONFIG.$property $mover]
        # Vivado returns packed RTL parameters as quoted binary strings.
        if {[regexp {^"([01]+)"$} $actual -> bits]} {
            scan $bits %b actual
        }
        if {$actual != $expected} {
            error "$viewport_codec viewport transport changed $property to '$actual' (expected $expected)"
        }
    }
    if {[llength [get_bd_intf_pins -quiet $codec/M_AXI]] != 0 ||
        [get_property CONFIG.INPUT_WIDTH $cdc] != 288 ||
        [get_property CONFIG.WAIT_MEMORY_DRAIN $cdc] ni {0 false}} {
        error "Expected a local-storage $viewport_codec viewport CDC with packet DMA only"
    }
    if {$hevc_viewport} {
        set requested [get_property CONFIG.CLKOUT2_REQUESTED_OUT_FREQ $clock_wizard]
        if {$requested != 187.5 || $codec_hz != 187500000} {
            error "Expected the HEVC viewport codec clock at 187.5 MHz"
        }
        puts "SCU200_HEVC_VIEWPORT_CLOCK_CONFIGURATION codec_mhz=$requested codec_bridge_hz=$codec_hz pcie_hz=[get_property CONFIG.FREQ_HZ $video]"
    }
    puts "SCU200_${viewport_codec}_VIEWPORT_WIRING_PASS"
}
if {$variant eq "prores-av1-full"} {
    puts "AV1_CLOCK_CONFIGURATION requested_mhz=$codec_mhz codec_axi_hz=[get_property CONFIG.FREQ_HZ $frames] pcie_axi_hz=[get_property CONFIG.FREQ_HZ $video]"
}
save_bd_design
