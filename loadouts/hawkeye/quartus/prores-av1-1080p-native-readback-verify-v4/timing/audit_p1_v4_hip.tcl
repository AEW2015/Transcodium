package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] ni {3 4}} {
    error "Usage: quartus_sta -t audit_p1_v4_hip.tcl project settings.tsv report_directory ?location_count?"
}
lassign $quartus(args) project settings output expected_locations
if {$expected_locations eq ""} {set expected_locations 4}
if {![string is integer -strict $expected_locations] || $expected_locations < 1} {
    error "Invalid logical capture location count"
}
set output [file normalize $output]
file mkdir $output
set locations [dict create]
set optimized [dict create]
set settings_file [open $settings r]
try {
    while {[gets $settings_file line] >= 0} {
        lassign [split $line "\t"] kind target value
        if {$kind eq "location"} {dict set locations $target $value}
        if {$kind eq "optimized_capture"} {
            if {$value ne "ON" || [dict exists $optimized $target]} {
                error "Invalid or duplicate optimized P1 V4 capture $target"
            }
            dict set optimized $target $value
        }
    }
} finally {
    close $settings_file
}
if {[dict size $locations] != $expected_locations} {error "Expected $expected_locations logical capture locations"}
set requested [dict merge $locations $optimized]

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set hip_launch_clock {pcie|endpoint|native_hip|pld_clk}
    set fabric_capture_clock {pcie|endpoint|native_hip|wys~CORE_CLK_OUT}
    set hip_launch_node {pcie|endpoint|native_hip|altpcie_a10_hip_pipen1b|wys~pld_clk.reg}
    set launch [get_clocks [list $hip_launch_clock]]
    set latch [get_clocks [list $fabric_capture_clock]]
    if {[get_collection_size $launch] != 1 || [get_collection_size $latch] != 1} {
        error "Native HIP launch and fabric capture clocks did not bind"
    }
    foreach clocks [list $launch $latch] {
        foreach_in_collection clock $clocks {
            if {[get_clock_info -period $clock] != 4.0} {error "Expected 4 ns native PCIe clock"}
        }
    }
    set filters [list]
    foreach target [dict keys $requested] {lappend filters [format {%s*} $target]}
    set registers [get_registers -nowarn $filters]
    set seen [dict create]
    foreach_in_collection reg $registers {
        set capture [get_node_info -name $reg]
        set logical [regsub {~DUPLICATE(_?[0-9]+)?$} $capture {}]
        if {[dict exists $requested $logical]} {dict lappend seen $logical $capture}
    }
    foreach target [dict keys $locations] {
        if {![dict exists $seen $target] || $target ni [dict get $seen $target]} {
            error "Missing canonical P1 V4 capture $target"
        }
    }
    foreach target [dict keys $optimized] {
        if {![dict exists $seen $target]} {error "Missing optimized P1 V4 capture $target"}
    }
    set evidence [open [file join $output captures.tsv] w]
    set whole_clock [open [file join $output failing.tsv] w]
    try {
        puts $evidence "report\tcorner\tcheck\tlogical\tcapture\tpaths\tlaunch_clock\tcapture_clock"
        puts $whole_clock "corner\tcheck\tslack_ns\tsource\ttarget"
        set index 0
        set corner_names [list]
        foreach_in_collection corner [get_available_operating_conditions] {
            set corner_name [get_operating_conditions_info -display_name $corner]
            set_operating_conditions $corner
            update_timing_netlist
            lappend corner_names $corner_name
            foreach check {setup hold} {
                set failing [get_timing_paths -$check -from_clock $launch -to_clock $latch -less_than_slack 0.0 -npaths 512]
                if {[get_collection_size $failing] >= 512} {error "Truncated direct HIP failure census"}
                foreach_in_collection path $failing {
                    set from [get_node_info -name [get_path_info -from $path]]
                    set to [get_node_info -name [get_path_info -to $path]]
                    puts $whole_clock [join [list $corner_name $check [get_path_info -slack $path] $from $to] "\t"]
                }
            }
            set capture_index 0
            foreach_in_collection reg $registers {
                set capture [get_node_info -name $reg]
                set logical [regsub {~DUPLICATE(_?[0-9]+)?$} $capture {}]
                if {![dict exists $requested $logical]} {continue}
                set limit [expr {$logical eq "pcie|application|rx_error_q" ? 8 : 1}]
                foreach check {setup hold} {
                    set flags [list -$check -from_clock $launch -to_clock $latch -to $reg -npaths $limit -nworst $limit]
                    set paths [get_timing_paths {*}$flags]
                    set count [get_collection_size $paths]
                    if {$count < 1} {error "Missing native HIP $check for $capture at $corner_name"}
                    foreach_in_collection path $paths {
                        set from [get_node_info -name [get_path_info -from $path]]
                        set to [get_node_info -name [get_path_info -to $path]]
                        if {$from ne $hip_launch_node || $to ne $capture} {
                            error "Wrong native HIP clock endpoint for $capture at $corner_name: $from to $to"
                        }
                    }
                    set name "$index-$capture_index-$check.rpt"
                    report_timing {*}$flags -detail full_path -file [file join $output $name]
                    puts $evidence [join [list $name $corner_name $check $logical $capture $count \
                                          $hip_launch_clock $fabric_capture_clock] "\t"]
                }
                incr capture_index
            }
            incr index
        }
        set expected {{Slow 900mV 100C Model} {Slow 900mV 0C Model} {Fast 900mV 100C Model} {Fast 900mV 0C Model}}
        if {[lsort $corner_names] ne [lsort $expected]} {error "Incomplete four-corner HIP capture census"}
        puts "P1_V4_HIP_AUDIT_COMPLETE logical=[dict size $seen] physical=$capture_index corners=$index"
    } finally {
        close $evidence
        close $whole_clock
    }
} finally {
    project_close
}
