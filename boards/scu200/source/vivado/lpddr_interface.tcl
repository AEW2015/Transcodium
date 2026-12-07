# Join the selected codec and common PCIe transport to the Vivado board preset.
set prores [expr {$profile eq "prores"}]
set striped_pairs [expr {$variant in {prores-stripe-dual-striped prores-stripe-four}}]
set dual [expr {$striped_pairs || $variant in {prores-stripe-dual prores-stripe-dual-dma}}]
set wide [expr {$dual || $variant eq "prores-stripe-wide"}]
set stripe [expr {$wide || $variant in {prores-stripe prores-stripe3}}]
set rtl [file join $platform .. rtl]
add_files [concat [glob $rtl/common/*.sv] [glob $rtl/$profile/*.sv]]
if {$variant eq "avc-selftest"} {
    add_files [list $rtl/avc/avc_pcm.sv $rtl/avc/avc_pcm_selftest.sv]
}
set_property BOARD_PART xilinx.com:scu200_p:part0:1.1 [current_project]
set_property XPM_LIBRARIES {XPM_CDC XPM_MEMORY XPM_FIFO} [current_project]
update_compile_order -fileset sources_1

source $outputs/../preset/build/block-design.tcl
current_bd_design microblaze_v_preset
set mover [create_bd_cell -type module -reference pcie_queued_codec_transport user_application]
if {$variant eq "avc-selftest"} {
    set_property CONFIG.AVC_SELFTEST 1 $mover
}
if {$prores} {
    set_property -dict [list CONFIG.INPUT_BASE 2147483648 CONFIG.INPUT_CAPACITY_BEATS 131072 \
        CONFIG.INPUT_SLOT_STRIDE 4194304 CONFIG.RESULT_BASE 2155872256 CONFIG.CAPACITY_BEATS 6144 \
        CONFIG.SLOT_STRIDE 262144 CONFIG.INPUT_FOURCC 1718641513 CONFIG.INPUT_WRITE_BURST_BEATS 4] $mover
    if {$stripe || $variant eq "prores-reread16"} {
        set_property CONFIG.INPUT_READ_BURST_BEATS 16 $mover
    }
}
if {$wide} {
    set_property -dict {CONFIG.INPUT_WIDTH 288 CONFIG.MAX_RX_REQUEST 128} $mover
}
if {$striped_pairs || $variant eq "prores-stripe-dual-dma"} {
    set credits [expr {$striped_pairs ? 4 : 8}]
    set_property -dict [list CONFIG.READ_WINDOW $credits CONFIG.INPUT_WRITE_BURST_BEATS 16] $mover
}
set video [get_bd_intf_pins -quiet $mover/M_AXI]
if {[llength $video] != 1} {error "User application M_AXI interface was not inferred"}
set smart [get_bd_cells axi_smc]
set existing [get_property CONFIG.NUM_SI $smart]
set memory_clocks [expr {$stripe ? 2 : 3}]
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
set_property -dict [list CONFIG.CLKOUT2_USED true CONFIG.CLKOUT2_REQUESTED_OUT_FREQ 200] $clock_wizard
set cdc [create_bd_cell -type module -reference codec_clock_bridge codec_cdc]
if {$wide} {
    set_property CONFIG.INPUT_WIDTH 288 $cdc
    if {$striped_pairs} {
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
set codec_reset [create_bd_cell -type ip -vlnv xilinx.com:ip:proc_sys_reset:5.0 rst_codec]
connect_bd_net [get_bd_pins clk_wiz_1/clk_out2] [get_bd_pins $cdc/codec_clk] \
    [get_bd_pins $codec/clk] [get_bd_pins $codec_reset/slowest_sync_clk]
connect_bd_net -net clk_wiz_1_locked [get_bd_pins $codec_reset/dcm_locked]
connect_bd_net -net resetn_1 [get_bd_pins $codec_reset/ext_reset_in]
connect_bd_net [get_bd_pins $codec_reset/peripheral_reset] [get_bd_pins $cdc/codec_clock_reset]
set memory_masters [list $mover]
if {$stripe} {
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
set independent [create_bd_cell -type ip -vlnv xilinx.com:ip:xlconstant codec_requires_idr]
set_property CONFIG.CONST_VAL 1 $independent
connect_bd_net [get_bd_pins $independent/dout] [get_bd_pins $mover/codec_needs_independent]
if {$stripe} {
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
if {[get_property CONFIG.NUM_CLKS $smart] != $memory_clocks ||
    (!$stripe && ([get_property CONFIG.DATA_WIDTH $frames] != 256 ||
                  [get_property CONFIG.FREQ_HZ $frames] != 200000000)) ||
    [get_property CONFIG.FREQ_HZ $video] != 250000000} {
    error "Unexpected PCIe or codec AXI wiring"
}
save_bd_design
