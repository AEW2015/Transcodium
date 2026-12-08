package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] ni {2 3}} {
    error "Usage: quartus_sta -t audit_read_stage.tcl project report_directory ?h2c-bar-followup?"
}
lassign $quartus(args) project output variant
set output [file normalize $output]
file mkdir $output
set app {pcie|application}
set specifications [list \
    [list address-admission [list $app|rx_sample?29?* $app|rx_sample?66?*] [list $app|read_address*]] \
    [list readback [list $app|read_address*] [list $app|completion_data*]] \
    [list request-metadata [list $app|read_tag* $app|read_requester*] \
        [list $app|completion_tag* $app|completion_requester*]]]
if {$variant eq "h2c-bar-followup"} {
    set offset_sources [list $app|rx_sample?29?*]
    foreach start {64 96} {
        for {set bit [expr {$start + 7}]} {$bit <= $start + 11} {incr bit} {
            lappend offset_sources $app|rx_sample?$bit?*
        }
    }
    set selects [list $app|read_h2c* $app|read_mailbox*]
    lappend specifications [list bar-predecode-admission $offset_sources $selects]
    lappend specifications [list bar-predecode-readback $selects [list $app|completion_data*]]
} elseif {$variant ne ""} {
    error "Unknown P2 read-stage variant $variant"
}

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set clock [get_clocks {pcie|endpoint|native_hip|wys~CORE_CLK_OUT}]
    if {[get_collection_size $clock] != 1} {error "Missing native PCIe core clock"}
    foreach_in_collection node $clock {
        if {[get_clock_info -period $node] != 4.0} {error "Expected a 250 MHz native PCIe core clock"}
    }
    set groups {}
    foreach specification $specifications {
        lassign $specification name launches captures
        set from [get_registers -nowarn $launches]
        set to [get_registers -nowarn $captures]
        if {[get_collection_size $from] == 0 || [get_collection_size $to] == 0} {
            error "Missing route endpoints for $name"
        }
        lappend groups [list $name $from $to]
    }
    set evidence [open [file join $output paths.tsv] w]
    try {
        puts $evidence "group\tcorner\tcheck\tlaunch_count\tcapture_count\tslack_ns\tlaunch\tcapture"
        set corner_index 0
        foreach_in_collection corner [get_available_operating_conditions] {
            set_operating_conditions $corner
            update_timing_netlist
            set corner_name [get_operating_conditions_info -display_name $corner]
            foreach group $groups {
                lassign $group name from to
                foreach check {setup hold} {
                    set arguments [list -$check -from_clock $clock -to_clock $clock -from $from -to $to -npaths 1]
                    set paths [get_timing_paths {*}$arguments]
                    if {[get_collection_size $paths] != 1} {error "No $check path for $name at $corner_name"}
                    foreach_in_collection path $paths {
                        set src [get_node_info -name [get_path_info -from $path]]
                        set dst [get_node_info -name [get_path_info -to $path]]
                        puts $evidence [join [list $name $corner_name $check [get_collection_size $from] \
                            [get_collection_size $to] [get_path_info -slack $path] $src $dst] \t]
                    }
                    report_timing {*}$arguments -detail full_path -file [file join $output $name-$corner_index-$check.rpt]
                }
            }
            incr corner_index
        }
        if {$corner_index != 4} {error "Expected four native PCIe operating corners"}
    } finally {
        close $evidence
    }
} finally {
    project_close
}
