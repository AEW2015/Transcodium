# Two 4 MiB input slots and two result slots in the LPDDR S0 aperture.
# Each H2C frame contains 1,080 packed rows of Y0 Cb Y1 Cr. The AXI write
# must retire before the transport can publish a slot to its read channel.
if {$variant ne "cam8-yuy8" || $pcie_hz != 125000000 || $codec_hz != 187500000 ||
    !$codec_local || $camera_av1 || $camera_overlap || $raw_replay} {
    error "Expected the 125 MHz Gen3 / 187.5 MHz memory replay shell"
}
set yuy8_config {
    CONFIG.INPUT_FOURCC 0x38797579
    CONFIG.INPUT_BASE 2147483648 CONFIG.INPUT_SLOT_STRIDE 4194304 CONFIG.INPUT_CAPACITY_BEATS 129600
    CONFIG.RESULT_BASE 2155872256 CONFIG.SLOT_STRIDE 4194304 CONFIG.CAPACITY_BEATS 131072
    CONFIG.INPUT_WIDTH 288 CONFIG.RESULT_WIDTH 68 CONFIG.RX_FILL_SKID 1
    CONFIG.MAX_RX_REQUEST 128 CONFIG.READ_WINDOW 4
    CONFIG.INPUT_WRITE_BURST_BEATS 16 CONFIG.INPUT_READ_BURST_BEATS 16
    CONFIG.RESULT_WRITE_BURST_BEATS 16 CONFIG.RESULT_READ_BURST_BEATS 16
}
set_property -dict $yuy8_config $mover

proc check_yuy8_bd {mover cdc codec wizard} {
    global yuy8_config
    foreach {property expected} $yuy8_config {
        set actual [get_property $property $mover]
        if {[regexp {^"([01]+)"$} $actual -> bits]} {scan $bits %b actual}
        if {$actual eq "true"} {set actual 1}
        if {$actual != $expected} {error "$property read back as $actual, expected $expected"}
    }
    if {[get_property CONFIG.INPUT_WIDTH $cdc] != 288 ||
        [get_property CONFIG.RESULT_WIDTH $cdc] != 68 ||
        [get_property CONFIG.WAIT_MEMORY_DRAIN $cdc] ni {0 false} ||
        [get_property CONFIG.CLKOUT2_REQUESTED_OUT_FREQ $wizard] != 187.5 ||
        [llength [get_bd_intf_pins -quiet $codec/M_AXI]] ||
        [llength [get_bd_ports -quiet cam_link_*]] ||
        [llength [get_bd_cells -quiet lpddrmc_0]] != 1} {
        error "Unexpected replay CDC, clock, codec or LPDDR interface"
    }
    puts "YUY8_BD_PASS clk=187500000 pcie=125000000 in=4147200 out=4194304"
}

proc check_yuy8_route {} {
    foreach ref {cam8_yuy8 stream_pair su65_av1_stream av2_stream} {
        if {[llength [get_cells -quiet -hier -filter "REF_NAME == $ref || ORIG_REF_NAME == $ref"]] != 1} {
            error "Expected one routed $ref"
        }
    }
    if {[llength [get_ports -quiet {mipi_* camera_*}]]} {error "Unexpected camera pads"}
    foreach {name freq} {clk_out2_microblaze_v_preset_clk_wiz_1_0 187.5 user_clk 125} {
        set clock [get_clocks -quiet $name]
        if {[llength $clock] != 1 || abs([get_property PERIOD $clock] - 1000.0 / $freq) > 0.002} {
            error "Unexpected clock $name"
        }
    }
    puts YUY8_ROUTED_BACKEND_PASS
}
