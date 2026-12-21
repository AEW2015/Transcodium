package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 2} {
    error "Usage: quartus_sta -t audit_v20_rx_captures.tcl project report_directory"
}
lassign $quartus(args) project output
set output [file normalize $output]
file mkdir $output
set hip_node {pcie|endpoint|native_hip|altpcie_a10_hip_pipen1b|wys~pld_clk.reg}

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set launch [get_clocks {pcie|endpoint|native_hip|pld_clk}]
    set latch [get_clocks {pcie|endpoint|native_hip|wys~CORE_CLK_OUT}]
    if {[get_collection_size $launch] != 1 || [get_collection_size $latch] != 1} {
        error "Expected one PCIe launch clock and one capture clock"
    }
    foreach clock [list $launch $latch] {
        foreach_in_collection node $clock {
            if {[get_clock_info -period $node] != 4.0} {error "Expected 4 ns PCIe clock period"}
        }
    }
    # Search canonical endpoints and Fitter-generated aliases. A surviving
    # register with the pre-scope name must also be audited if it exists.
    set captures {}
    foreach canonical {
        {pcie|application|rx_sample_single[6]}
        {pcie|application|rx_sample_single[0]}
        {pcie|application|rx_sample_single[7]}
        {pcie|application|rx_sample_single[8]}
        {pcie|application|rx_sample[91]}
        {pcie|endpoint|native_hip|altpcie_a10_hip_pipen1b|ltssmstate_r[0]}
        {pcie|endpoint|native_hip|altpcie_a10_hip_pipen1b|ltssmstate_r[1]}
    } {
        set matched [get_registers -nowarn "${canonical}*"]
        set names {}
        foreach_in_collection reg $matched {
            lappend names [get_node_info -name $reg]
        }
        if {[lsearch -exact $names $canonical] < 0} {
            error "Missing V20 canonical capture $canonical"
        }
        lappend captures "${canonical}*"
    }
    foreach legacy {{pcie|application|rx_sample[103]*} {pcie|application|rx_sample[128]*}
                    {pcie|application|rx_sample[133]*} {pcie|application|rx_sample[134]*}} {
        if {[get_collection_size [get_registers -nowarn $legacy]] > 0} {
            lappend captures $legacy
        }
    }
    set registers [get_registers -nowarn $captures]
    if {[get_collection_size $registers] < 7} {error "Incomplete V20 capture set"}
    set evidence [open [file join $output captures.tsv] w]
    try {
        puts $evidence "report\tcorner\tcheck\tcapture\tslack_ns\tsource"
        set corner_index 0
        foreach_in_collection corner [get_available_operating_conditions] {
            set corner_name [get_operating_conditions_info -display_name $corner]
            set_operating_conditions $corner
            update_timing_netlist
            set capture_index 0
            foreach_in_collection reg $registers {
                set register_name [get_node_info -name $reg]
                foreach check {setup hold} {
                    set paths [get_timing_paths -$check -from_clock $launch -to_clock $latch -to $reg -npaths 1]
                    if {[get_collection_size $paths] != 1} {error "Missing $check for $register_name at $corner_name"}
                    set report "${corner_index}-${capture_index}-${check}.rpt"
                    foreach_in_collection path $paths {
                        set from [get_node_info -name [get_path_info -from $path]]
                        set to [get_node_info -name [get_path_info -to $path]]
                        if {$from ne $hip_node || $to ne $register_name} {error "Unexpected path $from to $to"}
                        puts $evidence [join [list $report $corner_name $check $register_name [get_path_info -slack $path] $from] \t]
                    }
                    report_timing -$check -from_clock $launch -to_clock $latch -to $reg -npaths 1 \
                        -detail full_path -file [file join $output $report]
                }
                incr capture_index
            }
            incr corner_index
        }
        if {$corner_index != 4} {error "Expected four native PCIe corners, found $corner_index"}
        puts "COMMON_V20_PCIE_COMPLETE registers=[get_collection_size $registers] corners=$corner_index"
    } finally {
        close $evidence
    }
} finally {
    project_close
}
