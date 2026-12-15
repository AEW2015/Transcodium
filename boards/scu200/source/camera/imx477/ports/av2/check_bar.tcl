# Check actual routed PCIe-to-BAR slack when report_methodology flags TIMING-16.
open_checkpoint [lindex $argv 0]
set launch [get_clocks scu200_pcie_gt_top_i_n_12]
if {[llength $launch] != 1} {error "Unexpected PCIe clock"}
foreach bit {15 5 6 8} {
    set name [format {pcie_app_uscale_i/codec_platform/user_application/bar/sq_reg[0][3][%d]/CE} $bit]
    set endpoint [get_pins $name]
    if {[llength $endpoint] != 1} {error "Missing $name"}
    foreach delay {max min} {
        set path [get_timing_paths -from $launch -to $endpoint -delay_type $delay -max_paths 1]
        if {[llength $path] != 1} {error "No $delay path to $name"}
        set slack [get_property SLACK $path]
        puts "AV2_PCIE_BAR $name $delay slack=$slack start=[get_property STARTPOINT_PIN $path]"
        if {$slack < 0} {error "Negative slack on $name"}
    }
}
puts "AV2_PCIE_BAR_PASS"
