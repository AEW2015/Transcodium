package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 2} {
    error "Usage: quartus_sta -t audit_v20_all_pcie_setup.tcl project report_directory"
}
lassign $quartus(args) project output
set output [file normalize $output]
file mkdir $output
project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set launch [get_clocks {pcie|endpoint|native_hip|pld_clk}]
    set latch [get_clocks {pcie|endpoint|native_hip|wys~CORE_CLK_OUT}]
    foreach clock [list $launch $latch] {
        if {[get_collection_size $clock] != 1} {error "Missing native PCIe clock"}
        foreach_in_collection node $clock {
            if {[get_clock_info -period $node] != 4.0} {error "Expected a 250 MHz native PCIe clock"}
        }
    }
    set paths [open [file join $output failing.tsv] w]
    set counts [open [file join $output corners.tsv] w]
    try {
        puts $paths "corner\tslack_ns\tsource\ttarget"
        puts $counts "corner\tfailing_paths"
        set corners 0
        set max_paths 4096
        set source {pcie|endpoint|native_hip|altpcie_a10_hip_pipen1b|wys~pld_clk.reg}
        foreach_in_collection condition [get_available_operating_conditions] {
            set corner [get_operating_conditions_info -display_name $condition]
            set_operating_conditions $condition
            update_timing_netlist
            set failed [get_timing_paths -setup -from_clock $launch -to_clock $latch \
                             -less_than_slack 0.0 -npaths $max_paths]
            set count [get_collection_size $failed]
            if {$count >= $max_paths} {error "Truncated native PCIe endpoint inventory at $corner"}
            puts $counts [join [list $corner $count] \t]
            foreach_in_collection path $failed {
                set from [get_node_info -name [get_path_info -from $path]]
                if {$from ne $source} {error "Unexpected launch node $from"}
                set target [get_node_info -name [get_path_info -to $path]]
                puts $paths [join [list $corner [get_path_info -slack $path] $from $target] \t]
            }
            incr corners
        }
        if {$corners != 4} {error "Expected four native PCIe corners"}
        puts "COMMON_V20_ALL_PCIE_SETUP_COMPLETE corners=$corners"
    } finally {
        close $paths
        close $counts
    }
} finally {
    project_close
}
