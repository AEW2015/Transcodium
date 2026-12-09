# Run from an output directory with the assets produced by run_av1_fixed_picture.sh.
if {[llength $argv] != 1 || ![file isdirectory [lindex $argv 0]]} {
    error "Supply the fixed-picture simulation output directory"
}
set assets [file normalize [lindex $argv 0]]
set common [file normalize [file join [file dirname [info script]] .. rtl common]]
set part xcsu200p-sbva1024-2-e
set entropy_fast_path 0
set entropy_commit_retire 0
set reuse_sign_records 0
if {[info exists ::env(SCU200_AV1_ENTROPY_FAST_PATH)]} {set entropy_fast_path $::env(SCU200_AV1_ENTROPY_FAST_PATH)}
if {[info exists ::env(SCU200_AV1_ENTROPY_COMMIT_RETIRE)]} {set entropy_commit_retire $::env(SCU200_AV1_ENTROPY_COMMIT_RETIRE)}
if {[info exists ::env(SCU200_AV1_SIGN_RECORD_REUSE)]} {set reuse_sign_records $::env(SCU200_AV1_SIGN_RECORD_REUSE)}
set_param general.maxThreads 1
read_verilog -sv [file join $assets generated_dct.sv]
read_mem [file join $assets fixed-cdfs.hex]
foreach name {
    av1_fixed_picture_encoder av1_fixed_tile av1_tile_coeff_queue av1_inter_plane_schedule av1_hd_headers av1_frame_packet
    av1_picture_store av1_intra_edges av1_block_rows av1_block_recon_ddr av1_recon_plane
    av1_residual_tile av1_dct_coeff_tokens av1_adaptive_tile av1_cdf_bank av1_cdf_update
    entropy_step tile_bytes
} {
    read_verilog -sv [file join $common ${name}.sv]
}
set constraints [open encoder-clock.xdc w]
puts $constraints {create_clock -period 5.000 [get_ports clk]}
close $constraints
read_xdc encoder-clock.xdc
synth_design -mode out_of_context -top av1_fixed_picture_encoder -part $part \
    -generic CDF_FILE=fixed-cdfs.hex -generic PACKED_ULTRARAM=1 \
    -generic NO_FLUSH_FAST_PATH=$entropy_fast_path -generic RETIRE_NO_FLUSH_AT_COMMIT=$entropy_commit_retire \
    -generic REUSE_BASE_SIGN_RECORD=$reuse_sign_records
report_utilization -hierarchical -file synth-utilization.rpt
report_timing -max_paths 10 -file synth-paths.rpt
opt_design
place_design
phys_opt_design
route_design
report_timing_summary -file timing.rpt
report_utilization -file utilization.rpt
report_utilization -hierarchical -file utilization-hierarchical.rpt
report_timing -max_paths 10 -file routed-paths.rpt
report_methodology -file methodology.rpt
