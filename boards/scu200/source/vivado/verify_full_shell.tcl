# Validate the routed shell before exporting its programming image.
set core [get_cells -quiet -hier -filter {REF_NAME == PCIE4CEE4}]
if {[llength $core] != 1} {error "Expected one PCIe hard endpoint"}
set decoder [expr {$profile eq "prores" ? "prores_packet_decode_split" : "hevc_natural_decoder"}]
if {[llength [get_cells -quiet -hier -filter "REF_NAME == $decoder || ORIG_REF_NAME == $decoder"]] != 1} {
    error "Missing routed $profile decoder"
}
if {$variant eq "avc-selftest" &&
    [llength [get_cells -quiet -hier -filter {REF_NAME == avc_pcm_selftest || ORIG_REF_NAME == avc_pcm_selftest}]] != 1} {
    error "Missing routed AVC self-test"
}
if {$variant in {prores-stripe prores-stripe3 prores-stripe-wide} &&
    ([llength [get_cells -quiet -hier -filter {REF_NAME == prores_stripe_av1 || ORIG_REF_NAME == prores_stripe_av1}]] != 1 ||
     [llength [get_cells -quiet -hier -filter {REF_NAME == pitched_word_ddr || ORIG_REF_NAME == pitched_word_ddr}]] != 0)} {
    error "Expected one streaming ProRes pipeline with zero pixel frame stores"
}
report_timing_summary -report_unconstrained -file timing.rpt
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
