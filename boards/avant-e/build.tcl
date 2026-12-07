# SPDX-License-Identifier: 0BSD
if {[llength $argv] ni {3 4}} {
    error "usage: radiantc build.tcl OUTPUT_DIR REFERENCE_DIR echo|codec|gop|natural|prores|prores_fast|prores_direct|prores_parallel|avc_hevc|avc_hevc_superspeed|prores_avc|prores_avc_fast|prores_avc_wide|prores_avc_superspeed|prores_avc_profile2|prores_avc_profile3|prores_av1_stream|prores_av1_superspeed|prores_av1_buffered3|prores_av1_buffered3_diag|prores_av1_fast_ingress|prores_av1_burst|prores_av1_burst_regout|prores_av1_burst_batch ?SYSTEM_MHZ?"
}
lassign $argv output reference profile system_mhz
set board [file normalize [file dirname [info script]]]
set output [file normalize $output]
set reference [file normalize $reference]
set codec [file normalize [file join $board .. agilex5 quartus design codec]]
set scu_rtl [file normalize [file join $board .. scu200 source rtl]]
set profile_lanes [dict create prores_avc_profile2 2 prores_avc_profile3 3]
set profiled_avc [dict exists $profile_lanes $profile]
set avc_hevc [expr {$profile in {avc_hevc avc_hevc_superspeed}}]
set packed_avc [expr {$profiled_avc || $profile in {prores_avc_fast prores_avc_wide prores_avc_superspeed}}]
set av1_params [dict create prores_av1_stream PRORES_AV1=1 prores_av1_superspeed PRORES_AV1_SUPERSPEED=1 \
    prores_av1_buffered3 PRORES_AV1_BUFFERED3=1 prores_av1_buffered3_diag PRORES_AV1_BUFFERED3_DIAG=1 \
    prores_av1_fast_ingress PRORES_AV1_FAST_INGRESS=1 prores_av1_burst PRORES_AV1_BURST=1 \
    prores_av1_burst_regout PRORES_AV1_BURST_REGISTERED_READ=1 \
    prores_av1_burst_batch PRORES_AV1_BURST_BATCH=1]
set chunked_av1 [dict exists $av1_params $profile]
set stream_top [expr {$packed_avc || $chunked_av1}]
set prores [expr {$stream_top || $profile in {prores prores_fast prores_direct prores_parallel prores_avc}}]
set natural_pipeline [expr {$prores || $profile eq "natural"}]
set use_ddr [expr {$profile eq "gop" || ($natural_pipeline && !$stream_top)}]
if {!$natural_pipeline && !$avc_hevc && $profile ni {echo codec gop}} {error "unknown Avant-E profile $profile"}
if {$system_mhz eq ""} {set system_mhz [expr {$natural_pipeline && !$chunked_av1 ? 50 : 100}]}
set faster_av11_clock [expr {$profile eq "prores_av1_burst_batch" && $system_mhz eq "108.108"}]
if {!$faster_av11_clock && ($system_mhz ni {50 62.5 100} || ($system_mhz ne "100" && !$natural_pipeline))} {
    error "natural and ProRes profiles accept 50, 62.5 or 100 MHz; batched AV11 burst also accepts 108.108 MHz"
}
if {[file exists $output]} {error "choose a fresh output directory"}
file mkdir $output
cd $output
prj_create -name "avant_transcodium" -impl "impl" -dev LAV-AT-E70-3CSG841C -synthesis synplify
prj_set_device -family LAV-AT -device LAV-AT-E70 -package LFG1156 -performance 3 -operation COM
prj_set_strategy_value par_impose_hldtiming_correction=True
prj_add_source [file join $reference design demos ov5647 ft601_bridge.v] -work work
prj_add_source [file join $board avant_codec_protocol.sv] -work work
prj_add_source [file join $board avant_transcodium.sv] -work work
set constraints [file join $board avant_transcodium.pdc]
set pll [file join $reference design demos ov5647 ip generated rtl avant_pll.v]
if {$use_ddr || $stream_top} {
    # Radiant activates a single physical constraint file per implementation.
    set merged [open [file join $output avant_gop.pdc] w]
    set extra_constraints [expr {$stream_top ? "avant_stream_clock.pdc" : "avant_transcodium_ddr.pdc"}]
    foreach path [list $constraints [file join $board $extra_constraints]] {
        set source [open $path r]
        set pdc [read $source]
        if {$system_mhz ne "100"} {
            set divider [expr {round(4000.0 / $system_mhz)}]
            set pdc [string map [list {-multiply_by 4 -divide_by 5} "-multiply_by 32 -divide_by $divider"] $pdc]
        }
        if {$profile in {prores_av1_fast_ingress prores_av1_burst prores_av1_burst_regout prores_av1_burst_batch}} {
            # Keep the returning Gray read pointer within one source period.
            set pdc [string map [list {-to [get_clocks ft601_clk] 15.0} {-to [get_clocks ft601_clk] 10.0}] $pdc]
        }
        if {$profile in {prores_av1_burst_regout prores_av1_burst_batch}} {
            # The FIFO's synchronized Gray pointer guarantees that each
            # slot is stable before the receiving register may capture it.
            # Bound datapath delay and keep both domains' local timing.
            set pdc [string map [list \
                {set_max_delay -from [get_clocks ft601_clk]} \
                {set_max_delay -datapath_only -from [get_clocks ft601_clk]} \
                {set_max_delay -from [get_clocks sys_clk]} \
                {set_max_delay -datapath_only -from [get_clocks sys_clk]} \
                {set_min_delay -from [get_clocks ft601_clk] -to [get_clocks sys_clk] 0.001} \
                {set_false_path -hold -from [get_clocks ft601_clk] -to [get_clocks sys_clk]} \
                {set_min_delay -from [get_clocks sys_clk] -to [get_clocks ft601_clk] 0.001} \
                {set_false_path -hold -from [get_clocks sys_clk] -to [get_clocks ft601_clk]}] $pdc]
        }
        if {$faster_av11_clock && [file tail $path] eq $extra_constraints} {
            set pdc [string map [list \
                {-to [get_clocks sys_clk] 10.0} {-to [get_clocks sys_clk] 9.25} \
                {-to [get_clocks ft601_clk] 10.0} {-to [get_clocks ft601_clk] 9.25}] $pdc]
            append pdc {
# Asynchronous assertion and three-stage synchronous deassertion.
# Scope the exception to the three preset pins and time all data paths.
set_false_path -to [get_pins {sys_reset_Z[0]/PD}]
set_false_path -to [get_pins {sys_reset_Z[1]/PD}]
set_false_path -to [get_pins {sys_reset_Z[2]/PD}]
}
        }
        puts $merged $pdc
        close $source
    }
    close $merged
    set constraints [file join $output avant_gop.pdc]
    if {$system_mhz ne "100"} {
        # Keep the archived 4 GHz VCO and 125 MHz reference. Change only CLKOP.
        set input [open $pll r]
        set verilog [read $input]
        close $input
        if {[string first {.CLK0_DEL(40)} $verilog] < 0 ||
            [string first {.PLL_CLKOD0(11'h027)} $verilog] < 0} {
            error "unexpected PLL configuration in the Avant reference"
        }
        set pll [file join $output avant_pll.v]
        set generated [open $pll w]
        puts $generated [string map [list {.CLK0_DEL(40)} ".CLK0_DEL($divider)" \
            {.PLL_CLKOD0(11'h027)} [format ".PLL_CLKOD0(11'h%03x)" [expr {$divider - 1}]]] $verilog]
        close $generated
    }
}
prj_add_source $constraints -work work
if {$stream_top || $avc_hevc || $profile eq "prores_avc"} {
    prj_add_source [file join $board avant_stream_mailbox.sv] -work work
    prj_add_source [file join $scu_rtl avc avc_pcm.sv] -work work
}
if {$profile eq "echo"} {
    prj_set_impl_opt -impl impl {HDL_PARAM} "WITH_CODEC=0"
} elseif {$avc_hevc} {
    prj_add_source [file join $board avc_hevc_pcm.sv] -work work
    prj_add_source [file join $scu_rtl hevc hevc_pcm_encode.sv] -work work
    set stream_param [expr {$profile eq "avc_hevc_superspeed" ? "AVC_HEVC_SUPERSPEED=1" : "AVC_HEVC_STREAM=1"}]
    prj_set_impl_opt -impl impl {HDL_PARAM} $stream_param
} elseif {$natural_pipeline} {
    if {$prores} {
        foreach path [lsort [glob -directory [file join $scu_rtl prores] *.sv]] {
            prj_add_source $path -work work
        }
        prj_add_source [file join $scu_rtl common picture_banks.sv] -work work
        if {$stream_top} {
            prj_add_source [file join $board stream_run_pack.sv] -work work
        }
        if {$profile in {prores_avc_wide prores_avc_superspeed} || $profiled_avc} {
            prj_add_source [file join $scu_rtl avc avc_pcm_encode_wide.sv] -work work
            prj_add_source [file join $scu_rtl avc avc_run_pack_wide.sv] -work work
            if {$profiled_avc} {
                prj_set_impl_opt -impl impl {HDL_PARAM} "AVC_PROFILE_LANES=[dict get $profile_lanes $profile]"
            } elseif {$profile eq "prores_avc_superspeed"} {
                prj_set_impl_opt -impl impl {HDL_PARAM} "SUPERSPEED=1"
            } else {
                prj_set_impl_opt -impl impl {HDL_PARAM} "AVC_WIDE=1"
            }
        } elseif {$chunked_av1} {
            prj_set_impl_opt -impl impl {HDL_PARAM} [dict get $av1_params $profile]
        } elseif {$profile eq "prores_avc"} {
            prj_set_impl_opt -impl impl {HDL_PARAM} "PRORES_AVC_STREAM=1"
        } elseif {$profile eq "prores_parallel"} {
            prj_set_impl_opt -impl impl {HDL_PARAM} "PRORES_PARALLEL_PASSES=1"
        } elseif {$profile eq "prores_direct"} {
            prj_set_impl_opt -impl impl {HDL_PARAM} "PRORES_DIRECT_SUM=1"
        } elseif {$profile eq "prores_fast"} {
            prj_set_impl_opt -impl impl {HDL_PARAM} "PRORES_EARLY_SCALE=1"
        } elseif {!$stream_top} {
            prj_set_impl_opt -impl impl {HDL_PARAM} "PRORES_CODEC=1"
        }
    } else {
        foreach name {
            angular4 annex_b cabac context_init first_ctu first_ctu_ac hevc_idr_replay hevc_ip_surface_axi
            hevc_natural_reference_surface_io hevc_natural_scale_encode_axi hevc_reference_picture_banks
            intra_edges inverse_quant inverse_transform_lanes luma_boundary_cache natural_decoder
            parameter_guard reconstruct_plane residual_diag tu_fifo unsplit32_syntax
        } {
            prj_add_source [file join $scu_rtl hevc ${name}.sv] -work work
        }
        prj_set_impl_opt -impl impl {HDL_PARAM} "NATURAL_CODEC=1"
    }
    foreach name {
        color_hd_spatial entropy_step nv12_down2 pitched_picture_io pitched_word_ddr
        scale_encode_hd tile_bytes tile_size_counter
    } {
        prj_add_source [file join $scu_rtl common ${name}.sv] -work work
    }
    if {!$stream_top} {
        prj_add_source [file join $board avant_natural_codec.sv] -work work
    }
} else {
    foreach name {
        hevc_annexb hevc_annexb_ctu hevc_cabac_ctu_stream hevc_slice_header_reader hevc_ctu_color_map
        hevc_horizontal_reference planar_box2_packed av1_dc_gop1080 av1_tile_range_writer
        av1_bottom_luma_ac av1_luma_ac64 uhd_transcode
    } {
        prj_add_source [file join $codec ${name}.sv] -work work
    }
    prj_set_impl_opt -impl impl {include path} $codec
}
if {$use_ddr} {
    if {$profile eq "gop"} {
        foreach name {uhd_ddr_transcode uhd_surface_axi} {
            prj_add_source [file join $codec ${name}.sv] -work work
        }
    }
    prj_add_source [file join $board avant_usb_mailbox.sv] -work work
    prj_add_source [file join $board avant_transcodium_ddr.sv] -work work
    prj_add_source $pll -work work
    prj_add_source [file join $reference design vendor mc_1200 mc_1200.ipx] -work work
    prj_set_impl_opt top avant_transcodium_ddr
} elseif {$stream_top} {
    prj_add_source [file join $board avant_usb_mailbox.sv] -work work
    prj_add_source [file join $board avant_prores_avc_fast.sv] -work work
    if {$profile eq "prores_av1_buffered3_diag"} {
        prj_add_source [file join $board avant_prores_av1_diag.sv] -work work
    }
    prj_add_source $pll -work work
    prj_set_impl_opt top avant_prores_avc_fast
} else {
    prj_set_impl_opt top avant_transcodium
}
prj_save
foreach stage {Synthesis Map PAR} {
    if {[prj_run $stage -impl impl] != 0} {error "$stage failed"}
}
prj_run Export -impl impl -task Bitgen
prj_close
set bitstream [file join $output impl avant_transcodium_impl.bit]
if {![file isfile $bitstream] || ![file size $bitstream]} {error "bitstream missing or empty"}
