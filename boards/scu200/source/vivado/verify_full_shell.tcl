# Validate the routed shell before exporting its programming image.
foreach {port pin} {sys_clk_p AC6 sys_clk_n AC5 sys_rst_n D20} {
    if {[get_property PACKAGE_PIN [get_ports $port]] ne $pin} {
        error "Unexpected Rev B PCIe pin for $port (expected $pin)"
    }
}
set core [get_cells -quiet -hier -filter {REF_NAME == PCIE4CEE4}]
if {[llength $core] != 1} {error "Expected one PCIe hard endpoint"}
set decoder [expr {$profile eq "prores" ? "prores_packet_decode_split" : "hevc_natural_decoder"}]
set codec_count [expr {$variant in {prores-stripe-dual prores-stripe-dual-dma prores-stripe-dual-striped prores-stripe-four} ? 2 : 1}]
if {$replay} {
    if {[llength [get_cells -quiet -hier -filter {REF_NAME == av1_backend_replay || ORIG_REF_NAME == av1_backend_replay}]] != 1} {
        error "Missing routed AV1 replay endpoint"
    }
} elseif {[llength [get_cells -quiet -hier -filter "REF_NAME == $decoder || ORIG_REF_NAME == $decoder"]] != $codec_count} {
    error "Expected $codec_count routed $profile decoder(s)"
}
if {$variant eq "avc-selftest" &&
    [llength [get_cells -quiet -hier -filter {REF_NAME == avc_pcm_selftest || ORIG_REF_NAME == avc_pcm_selftest}]] != 1} {
    error "Missing routed AVC self-test"
}
if {$avc_viewport &&
    ([llength [get_cells -quiet -hier -filter {REF_NAME == prores_avc_pcm_dma || ORIG_REF_NAME == prores_avc_pcm_dma}]] != 1 ||
     [llength [get_cells -quiet -hier -filter {REF_NAME == avc_pcm_encode || ORIG_REF_NAME == avc_pcm_encode}]] != 1 ||
     [llength [get_cells -quiet -hier -filter {REF_NAME == pitched_word_ddr || ORIG_REF_NAME == pitched_word_ddr}]] != 0)} {
    error "Expected one routed AVC viewport and encoder with local pixel storage"
}
if {$variant eq "prores-avc-full-intra"} {
    foreach ref {prores_avc_full_intra_axi avc_prepared_full_intra avc_prepared_row_refill_axi avc_prepared_row_cache pitched_word_ddr} {
        if {[llength [get_cells -quiet -hier -filter "REF_NAME == $ref || ORIG_REF_NAME == $ref"]] != 1} {
            error "Expected one full-picture AVC instance of $ref"
        }
    }
    foreach {clock_name expected_mhz} {clk_out2_microblaze_v_preset_clk_wiz_1_0 187.5 user_clk 250.0} {
        set clock [get_clocks -quiet $clock_name]
        if {[llength $clock] != 1 || abs([get_property PERIOD $clock] - 1000.0 / $expected_mhz) > 0.002} {
            error "Unexpected routed full-picture AVC clock $clock_name"
        }
    }
    puts SCU200_AVC_FULL_INTRA_ROUTED_BACKEND_PASS
}
if {$pcm_full} {
    set pcm_encoder [expr {$variant eq "prores-avc-full-pcm" ? "avc_pcm_full_encode" : $pcm_result_pair ? "hevc_pcm_full_encode_wide" : "hevc_pcm_full_encode"}]
    foreach ref [list $full_pcm_ref $pcm_encoder avc_prepared_row_refill_axi avc_prepared_row_cache pitched_word_ddr] {
        if {[llength [get_cells -quiet -hier -filter "REF_NAME == $ref || ORIG_REF_NAME == $ref"]] != 1} {
            error "Expected one routed full-picture PCM instance of $ref"
        }
    }
    foreach {clock_name expected_mhz} {clk_out2_microblaze_v_preset_clk_wiz_1_0 187.5 user_clk 250.0} {
        set clock [get_clocks -quiet $clock_name]
        if {[llength $clock] != 1 || abs([get_property PERIOD $clock] - 1000.0 / $expected_mhz) > 0.002} {
            error "Unexpected routed PCM clock $clock_name"
        }
    }
}
if {$hevc_viewport} {
    foreach ref {prores_hevc_main_dma hevc_main_viewport_writer} {
        if {[llength [get_cells -quiet -hier -filter "REF_NAME == $ref || ORIG_REF_NAME == $ref"]] != 1} {
            error "Expected one routed HEVC viewport implementation of $ref"
        }
    }
    foreach ref {avc_pcm_encode pitched_word_ddr} {
        if {[llength [get_cells -quiet -hier -filter "REF_NAME == $ref || ORIG_REF_NAME == $ref"]] != 0} {
            error "Unexpected cell $ref in the local-storage HEVC viewport"
        }
    }
    foreach {clock_name expected_mhz} {clk_out2_microblaze_v_preset_clk_wiz_1_0 187.5 user_clk 250.0} {
        set clock [get_clocks -quiet $clock_name]
        if {[llength $clock] != 1} {error "Expected one routed clock named $clock_name"}
        set period [get_property PERIOD $clock]
        if {abs($period - 1000.0 / $expected_mhz) > 0.002} {
            error "Unexpected routed clock period for $clock_name: $period ns"
        }
        puts "SCU200_HEVC_VIEWPORT_ROUTED_CLOCK name=$clock_name period_ns=$period expected_mhz=$expected_mhz"
    }
    puts SCU200_HEVC_VIEWPORT_ROUTED_BACKEND_PASS
}
if {$quality_diag &&
    ([llength [get_cells -quiet -hier -filter {REF_NAME == prores_quality_diagnostic || ORIG_REF_NAME == prores_quality_diagnostic}]] != 1 ||
     [llength [get_cells -quiet -hier -filter {REF_NAME == pitched_word_ddr || ORIG_REF_NAME == pitched_word_ddr}]] != 0)} {
    error "Expected one routed ProRes quality diagnostic with zero pixel frame stores"
}
if {$variant eq "prores-av1-full"} {
    foreach {port pin} {sys_clk_p AC6 sys_clk_n AC5 sys_rst_n D20} {
        if {[get_property PACKAGE_PIN [get_ports $port]] ne $pin} {
            error "Unexpected Rev B PCIe pin for $port"
        }
    }
    puts SCU200_REV_B_PCIE_PINS_PASS
}
if {$variant in {prores-av1-fixed prores-av1-full} &&
    ([llength [get_cells -quiet -hier -filter {REF_NAME == av1_fixed_picture_encoder || ORIG_REF_NAME == av1_fixed_picture_encoder}]] != 1 ||
     [llength [get_cells -quiet -hier -filter {REF_NAME == pitched_word_ddr || ORIG_REF_NAME == pitched_word_ddr}]] != 1)} {
    error "Expected one fixed AV1 encoder and one pixel frame store"
}
if {$window_memory &&
    [llength [get_cells -quiet -hier -filter {REF_NAME == av1_window_store || ORIG_REF_NAME == av1_window_store}]] != 1} {
    error "Missing fixed AV1 window memory"
}
if {$dual_source &&
    [llength [get_cells -quiet -hier -filter {REF_NAME == av1_frame_write_arbiter || ORIG_REF_NAME == av1_frame_write_arbiter}]] != 1} {
    error "Missing dual-source frame write arbiter"
}
if {$stripe && !$replay && !$quality_diag &&
    ([llength [get_cells -quiet -hier -filter {REF_NAME == prores_stripe_av1 || ORIG_REF_NAME == prores_stripe_av1}]] != $codec_count ||
     [llength [get_cells -quiet -hier -filter {REF_NAME == pitched_word_ddr || ORIG_REF_NAME == pitched_word_ddr}]] != 0)} {
    error "Expected $codec_count streaming ProRes pipeline(s) with zero pixel frame stores"
}
report_timing_summary -report_unconstrained -file timing.rpt
if {$variant in {prores-av1-fixed prores-av1-full}} {report_methodology -file methodology.rpt}
report_utilization -hierarchical -file hierarchy.rpt
report_route_status -file route_status.rpt
report_cdc -details -file cdc.rpt
report_exceptions -coverage -file cdc_exceptions.rpt
report_bus_skew -file bus_skew.rpt
report_drc -file drc.rpt
set setup [get_property SLACK [get_timing_paths -delay_type max -max_paths 1]]
set hold [get_property SLACK [get_timing_paths -delay_type min -max_paths 1]]
puts "PLATFORM_SHELL_TIMING setup=$setup hold=$hold"
if {$setup < 0 || $hold < 0} {error "Physical shell timing failed"}
file copy -force $physical_pdi $outputs/codec_shell.pdi
puts PLATFORM_CODEC_SHELL_BUILD_PASS
