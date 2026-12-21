package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] < 3} {
    error "Usage: quartus_sta -t audit.tcl project revision output_directory ?expected_clock_pattern ...?"
}
lassign $quartus(args) project revision out
set expected [lrange $quartus(args) 3 end]
set out [file normalize $out]

project_open -revision $revision $project
try {
    create_timing_netlist
    read_sdc
    update_timing_netlist
    file mkdir $out

    report_clocks -file [file join $out clocks.rpt]
    report_sdc -file [file join $out sdc.rpt]
    report_sdc -ignored -file [file join $out ignored-sdc.rpt]
    report_exceptions -ignored -file [file join $out ignored-exceptions.rpt]
    report_ucp -file [file join $out unconstrained.rpt]
    report_clock_transfers -file [file join $out clock-transfers.rpt]

    set missing {}
    set collections [open [file join $out clock-matches.tsv] w]
    try {
        puts $collections "pattern\tname\tperiod_ns"
        foreach pattern [linsert $expected 0 *] {
            set clocks [get_clocks -nowarn $pattern]
            if {[get_collection_size $clocks] == 0} {
                lappend missing $pattern
                puts $collections "$pattern\tMISSING\t"
            }
            foreach_in_collection clock $clocks {
                puts $collections [join [list $pattern [get_clock_info -name $clock] \
                                             [get_clock_info -period $clock]] \t]
            }
        }
    } finally {
        close $collections
    }

    set operating_conditions [get_available_operating_conditions]
    if {[get_collection_size $operating_conditions] == 0} {
        error "No operating conditions in the timing netlist for $revision"
    }
    set numeric [open [file join $out slack.tsv] w]
    try {
        puts $numeric "corner\tanalysis\tclock\tslack_ns\tstartpoint\tendpoint"
        set index 0
        foreach_in_collection condition $operating_conditions {
            set_operating_conditions $condition
            update_timing_netlist
            set name [get_operating_conditions_info -display_name $condition]
            foreach kind {setup hold recovery removal} {
                set report [file join $out corner-${index}-${kind}.rpt]
                report_timing -$kind -npaths 3 -detail full_path -file $report
                foreach_in_collection clock [get_clocks *] {
                    set clock_name [get_clock_info -name $clock]
                    set paths [get_timing_paths -$kind -to_clock $clock -npaths 1]
                    if {[get_collection_size $paths] == 0} {
                        puts $numeric [join [list $name $kind $clock_name NONE {} {}] \t]
                    }
                    foreach_in_collection path $paths {
                        puts $numeric [join [list $name $kind $clock_name [get_path_info -slack $path] \
                                                 [get_node_info -name [get_path_info -from $path]] \
                                                 [get_node_info -name [get_path_info -to $path]]] \t]
                    }
                }
            }
            incr index
        }
    } finally {
        close $numeric
    }

    if {[llength $missing]} {
        error "Clock selectors matched no clocks: [join $missing {, }]"
    }
    puts "Clock and timing evidence for $revision is in $out"
} finally {
    project_close
}
