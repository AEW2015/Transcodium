# Check actual routed PCIe-to-BAR slack when report_methodology flags TIMING-16.
open_checkpoint [lindex $argv 0]
set launch [get_clocks scu200_pcie_gt_top_i_n_12]
if {[llength $launch] != 1} {error "Unexpected PCIe clock"}
set report [lindex $argv 1]
if {$report eq ""} {
    set report [file join [file dirname [lindex $argv 0]] xilinx_pcie4_uscale_ep_methodology_drc_routed.rpt]
}
set stream [open $report r]
set names {}
set warnings 0
while {[gets $stream line] >= 0} {
    if {[regexp {^TIMING-16#[0-9]+ Warning} $line]} {incr warnings}
    if {[regexp {^There is a large setup violation .*CORECLK \(clocked by scu200_pcie_gt_top_i_n_12\) and (\S+) \(clocked by user_clk\)} $line -> name]} {
        lappend names $name
    }
}
close $stream
if {$warnings == 0 || [llength $names] != $warnings} {
    error "Review TIMING-16 report, expected PCIe CORECLK to user_clk warnings"
}
foreach name $names {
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
puts "AV2_PCIE_BAR_PASS endpoints=$warnings"
