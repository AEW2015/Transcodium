set outputs [pwd]
set platform [file dirname [file normalize [info script]]]
set baseline $outputs/../pcie
open_project $baseline/example/scu200_pcie_ex/scu200_pcie_ex.xpr
save_project_as -force -exclude_run_results platform_codec_shell $outputs/project
set original_app [get_files -of_objects [get_filesets sources_1] *pcie_app_lite.v]
set original_top [get_files -of_objects [get_filesets sources_1] *xilinx_pcie4_uscale_ep.v]
if {[llength $original_app] != 1 || [llength $original_top] != 1} {
    error "Expected one copy of the lean application and hard PCIe top"
}
lassign $argv profile jobs stage variant
if {$profile ni {hevc prores} || $stage ni {wire route}} {error "Expected hevc|prores, jobs and wire|route"}
if {$variant ni {{} avc-selftest} && !($profile eq "prores" && $variant in {
    av1-replay av1-replay-dma4 prores-av1-fixed prores-av1-full prores-avc-pcm-viewport prores-avc-full-intra prores-avc-full-pcm prores-hevc-full-pcm prores-hevc-full-pcm-wide prores-hevc-main-viewport prores-quality-diag prores-reread16 prores-stripe prores-stripe3 prores-stripe-wide
    prores-stripe-dual prores-stripe-dual-dma prores-stripe-dual-striped prores-stripe-four
})} {
    error "Unknown shell variant '$variant' for $profile"
}
set physical_pcie [get_ips scu200_pcie]
if {[llength $physical_pcie] != 1} {error "Expected one cloned PCIe IP"}
set physical_xci [file normalize [get_property IP_FILE $physical_pcie]]
if {![string match "[file normalize $outputs/project]/*" $physical_xci]} {
    error "Expected candidate-local PCIe IP"
}
set flr_property CONFIG.PF0_DEV_CAP_FUNCTION_LEVEL_RESET_CAPABLE
set_property $flr_property true $physical_pcie
if {$variant in {av1-replay-dma4 prores-av1-fixed prores-av1-full prores-avc-pcm-viewport prores-avc-full-intra prores-avc-full-pcm prores-hevc-full-pcm prores-hevc-full-pcm-wide prores-hevc-main-viewport prores-quality-diag prores-stripe-dual-dma prores-stripe-dual-striped prores-stripe-four}} {
    set tag_property CONFIG.axisten_if_enable_client_tag
    set_property $tag_property true $physical_pcie
    if {![get_property $tag_property $physical_pcie]} {error "Requester client tags did not apply"}
}
generate_target {synthesis simulation} $physical_pcie
if {![get_property $flr_property $physical_pcie]} {error "PF0 FLR capability did not apply"}
source $platform/lpddr_interface.tcl

set bd [get_files -of_objects [get_filesets sources_1] *microblaze_v_preset.bd]
if {[llength $bd] != 1} {error "Expected one physical memory block design"}
set rom_wrapper [make_wrapper -files $bd -top]
puts [exec python3 $platform/wire_full_shell.py $rom_wrapper $original_app $original_top $outputs]
remove_files [list $original_app $original_top]
set original_dma [get_files -of_objects [get_filesets sources_1] *lite_dma.sv]
if {[llength $original_dma]} {remove_files $original_dma}
add_files [list $rom_wrapper $outputs/pcie_app_codec_board.v $outputs/pcie_codec_board_top.v]
set_property -dict [list TOP xilinx_pcie4_uscale_ep] [get_filesets sources_1]
add_files -fileset constrs_1 $platform/codec_clock_bridge.xdc
set_property -dict [list SCOPED_TO_REF codec_clock_bridge] [get_files $platform/codec_clock_bridge.xdc]
add_files -fileset constrs_1 $platform/lpddr_calibration_gate.xdc
set_property SCOPED_TO_REF lpddr_calibration_gate [get_files $platform/lpddr_calibration_gate.xdc]
update_compile_order -fileset sources_1
if {$stage eq "wire"} {
    puts SCU200_WIRING_PASS
    exit
}

launch_runs impl_1 -to_step write_bitstream -jobs $jobs
wait_on_run impl_1
set status [get_property STATUS [get_runs impl_1]]
if {![string match "*Complete*" $status]} {error "Physical shell implementation failed: $status"}
open_run impl_1
set images [glob -directory [get_property DIRECTORY [get_runs impl_1]] *.pdi]
if {[llength $images] != 1} {error "Expected one packaged trial image"}
set physical_pdi [lindex $images 0]
if {$wide} {
    set setup [get_property SLACK [get_timing_paths -delay_type max -max_paths 1]]
    if {$setup < 0 && $setup >= -0.200} {
        phys_opt_design -directive AggressiveExplore
        if {$pcm_result_pair} {
            set incomplete [get_nets -quiet -hier -filter {ROUTE_STATUS == UNROUTED || ROUTE_STATUS == PARTIAL}]
            if {[llength $incomplete]} {
                route_design -nets $incomplete
            }
        }
        set setup [get_property SLACK [get_timing_paths -delay_type max -max_paths 1]]
        set hold [get_property SLACK [get_timing_paths -delay_type min -max_paths 1]]
        if {$setup >= 0 && $hold >= 0} {
            set stem [file join $outputs postroute]
            write_checkpoint -force ${stem}.dcp
            write_bitstream -force ${stem}.bit
            exec bootgen -arch spartanup -image ${stem}.bif -w -o ${stem}.pdi
            set physical_pdi ${stem}.pdi
        }
    }
}
source $platform/verify_full_shell.tcl
