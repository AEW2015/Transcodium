# Resume a completed or stopped camera implementation without regenerating IP.
set outputs [pwd]
set platform [file dirname [file normalize [info script]]]
set jobs [lindex $argv 0]
open_project $outputs/project/platform_codec_shell.xpr
if {![file exists $outputs/pcie_codec_board_top.v] ||
    ![info exists ::env(SCU200_IMX477_SOURCE)]} {
    error "This project is missing the camera shell"
}
foreach run [get_runs -filter {STATUS =~ "*ERROR*" || STATUS =~ "*Error*" || STATUS =~ "*Failed*" || STATUS =~ "*Running*"}] {
    reset_run $run
}
foreach run [get_runs -filter {IS_SYNTHESIS}] {
    if {![string match "*Complete*" [get_property STATUS $run]]} {
        set_property STEPS.SYNTH_DESIGN.TCL.PRE $platform/imx477_synth_pre.tcl $run
    }
}
set impl [get_runs impl_1]
if {![string match "*Complete*" [get_property STATUS $impl]]} {
    if {[info exists ::env(SCU200_INCREMENTAL_DCP)]} {
        set reference [file normalize $::env(SCU200_INCREMENTAL_DCP)]
        if {![llength [get_files -quiet $reference]]} {
            add_files -fileset utils_1 -norecurse $reference
        }
        set_property AUTO_INCREMENTAL_CHECKPOINT 0 $impl
        set_property INCREMENTAL_CHECKPOINT $reference $impl
        set_property INCREMENTAL_CHECKPOINT.DIRECTIVE TimingClosure $impl
    } else {
        reset_property INCREMENTAL_CHECKPOINT $impl
        set_property AUTO_INCREMENTAL_CHECKPOINT 0 $impl
    }
    reset_run $impl
    launch_runs impl_1 -to_step write_bitstream -jobs $jobs
    wait_on_run impl_1
}
set status [get_property STATUS [get_runs impl_1]]
if {![string match "*Complete*" $status]} {error "Camera shell implementation failed: $status"}
open_run impl_1
set images [glob -directory [get_property DIRECTORY [get_runs impl_1]] *.pdi]
if {[llength $images] != 1} {error "Expected one camera trial image"}
set physical_pdi [lindex $images 0]
set setup [get_property SLACK [get_timing_paths -delay_type max -max_paths 1]]
if {$setup < 0 && $setup >= -0.500} {
    phys_opt_design -directive AggressiveExplore
    set setup [get_property SLACK [get_timing_paths -delay_type max -max_paths 1]]
    set hold [get_property SLACK [get_timing_paths -delay_type min -max_paths 1]]
    if {$setup >= 0 && $hold >= 0} {
        write_checkpoint -force $outputs/camera-postroute.dcp
        write_bitstream -force $outputs/camera-postroute.bit
        set physical_pdi $outputs/camera-postroute.pdi
        exec bootgen -arch spartanuplus -image $outputs/camera-postroute.bif -w on -o $physical_pdi
    }
}

set profile prores
set variant prores-av1-full
set codec_mhz 187.5
set pcie_mhz [get_property CONFIG.axisten_freq [get_ips scu200_pcie]]
set camera_av1 1
set window_memory 1
set dual_source 1
foreach flag {mp4_encode mp4_probe replay quality_diag avc_viewport hevc_viewport pcm_full stripe} {
    set $flag 0
}
source $platform/verify_full_shell.tcl
