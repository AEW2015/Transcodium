package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] ni {2 3}} {
    error "Usage: quartus_sta -t audit_c8_hip_captures.tcl project report_directory ?measured_capture_targets?"
}
lassign $quartus(args) project output measured_targets
set output [file normalize $output]
file mkdir $output
set logical_targets {{pcie|link_up_sync} {payload_dma|rx_sample_error}}
set residual_targets {{pcie|application|rx_sample[99]} {pcie|application|rx_valid_q}}
set shared_controls {{pcie|shared_rx_capture.error_q} {pcie|shared_rx_capture.bar0_q} {pcie|application|rx_valid_q}}
if {[lsort $measured_targets] eq [lsort $residual_targets]} {
    set logical_targets [concat $logical_targets $measured_targets]
} elseif {$measured_targets ne ""} {
    if {[llength $measured_targets] != [llength [lsort -unique $measured_targets]]} {
        error "P4 shared HIP capture targets must be unique"
    }
    foreach target $shared_controls {
        if {$target ni $measured_targets} {error "Missing P4 shared HIP qualifier $target"}
    }
    foreach target $measured_targets {
        if {$target ni $shared_controls &&
            (![regexp {^pcie\|shared_rx_capture\.data_q\[(0|[1-9][0-9]{0,2})\]$} $target -> bit] || $bit > 255)} {
            error "Unexpected P4 shared HIP capture target $target"
        }
    }
    set logical_targets [linsert $measured_targets 0 {pcie|link_up_sync}]
}

proc write_hip_census {table worst launch capture corner index output} {
    foreach check {setup hold} {
        set scope [list -$check -from_clock $launch -to_clock $capture]
        set paths [get_timing_paths {*}$scope -less_than_slack 0.0 -npaths 512 -nworst 1]
        set count [get_collection_size $paths]
        if {$count >= 512} {error "Truncated direct HIP $check endpoint census at $corner"}
        foreach_in_collection path $paths {
            set from [get_node_info -name [get_path_info -from $path]]
            set to [get_node_info -name [get_path_info -to $path]]
            puts $table [join [list $corner $check [get_path_info -slack $path] $from $to] \t]
        }
        set paths [get_timing_paths {*}$scope -npaths 1]
        if {[get_collection_size $paths] != 1} {error "Missing native HIP $check path at $corner"}
        foreach_in_collection path $paths {
            set from [get_node_info -name [get_path_info -from $path]]
            set to [get_node_info -name [get_path_info -to $path]]
            puts $worst [join [list $corner $check [get_path_info -slack $path] $from $to $count] \t]
        }
        if {$count > 0} {
            report_timing {*}$scope -less_than_slack 0.0 -npaths 512 -nworst 1 -detail full_path \
                -file [file join $output "clock-pair-$index-$check-failing.rpt"]
        }
    }
}

proc write_named_hip_paths {table source launch logical corner index capture_base output} {
    set pattern [string map {{[} ? {]} ?} $logical]
    set captures [get_keepers -nowarn $pattern*]
    if {[get_collection_size $captures] == 0} {error "No fitted captures for $logical"}
    set names {}
    set negative 0
    foreach_in_collection capture $captures {
        set name [get_node_info -name $capture]
        set suffix [string range $name [string length $logical] end]
        if {[string first $logical $name] != 0 ||
            ($suffix ne "" && ![regexp {^~DUPLICATE(_?[0-9]+)?$} $suffix]) || $name in $names} {
            error "Unexpected or ambiguous fitted capture $name for $logical"
        }
        lappend names $name
        # Use the object from the scoped collection. A fresh string lookup can
        # resolve a canonical name together with a physical duplicate.
        foreach check {setup hold} {
            set flags [list -$check -from $source -to $capture -npaths 1]
            set paths [get_timing_paths {*}$flags]
            if {[get_collection_size $paths] != 1} {error "Missing $name $check path at $corner"}
            set report "capture-$capture_base-[llength $names]-$index-$check.rpt"
            foreach_in_collection path $paths {
                set from [get_node_info -name [get_path_info -from $path]]
                set to [get_node_info -name [get_path_info -to $path]]
                if {$from ne $launch || $to ne $name} {error "Unexpected HIP arc $from -> $to"}
                set slack [get_path_info -slack $path]
                if {$slack < 0} {incr negative}
                puts $table [join [list $logical $corner $check $slack \
                    [get_path_info -data_delay $path] [get_path_info -num_logic_levels $path] $from $to $report] \t]
            }
            report_timing {*}$flags -detail full_path -file [file join $output $report]
        }
    }
    return [list [lsort $names] $negative]
}

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set launch {pcie|endpoint|native_hip|altpcie_a10_hip_pipen1b|wys~pld_clk.reg}
    set source [get_keepers -nowarn $launch]
    if {[get_collection_size $source] != 1} {error "Expected one HIP hard-block launch node"}
    set source_clock [get_clocks -nowarn {pcie|endpoint|native_hip|pld_clk}]
    set capture_clock [get_clocks -nowarn {pcie|endpoint|native_hip|wys~CORE_CLK_OUT}]
    foreach clocks [list $source_clock $capture_clock] {
        if {[get_collection_size $clocks] != 1} {error "Missing or ambiguous native HIP clock"}
        foreach_in_collection clock $clocks {
            if {[get_clock_info -period $clock] != 4.0} {error "Expected 4 ns native HIP clock"}
        }
    }

    set table [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
    set failing [open [file join $output clock-pair-failing.tsv] {WRONLY CREAT EXCL}]
    set pair_worst [open [file join $output clock-pair-worst.tsv] {WRONLY CREAT EXCL}]
    set issues [open [file join $output binding-issues.tsv] {WRONLY CREAT EXCL}]
    try {
        puts $table "logical_capture\tcorner\tcheck\tslack_ns\tdata_delay_ns\tlogic_levels\tlaunch\tcapture\treport"
        puts $failing "corner\tcheck\tslack_ns\tsource\ttarget"
        puts $pair_worst "corner\tcheck\tslack_ns\tsource\ttarget\tfailing_endpoints"
        puts $issues "logical_capture\tcorner\tissue"
        set corners {}
        set bindings {}
        set errors 0
        foreach_in_collection condition [get_available_operating_conditions] {
            set corner [get_operating_conditions_info -display_name $condition]
            set_operating_conditions $condition
            update_timing_netlist
            set index [llength $corners]
            write_hip_census $failing $pair_worst $source_clock $capture_clock $corner $index $output
            foreach logical $logical_targets {
                set capture_base [lsearch -exact $logical_targets $logical]
                if {[catch {write_named_hip_paths $table $source $launch $logical $corner $index $capture_base $output} result]} {
                    incr errors
                    puts $issues [join [list $logical $corner $result] \t]
                    continue
                }
                lassign $result names negative
                if {[dict exists $bindings $logical] && [dict get $bindings $logical] ne $names} {
                    incr errors
                    puts $issues [join [list $logical $corner "capture set changed across corners"] \t]
                } else {
                    dict set bindings $logical $names
                }
                if {$negative} {
                    incr errors
                    puts $issues [join [list $logical $corner "$negative named paths have negative slack"] \t]
                }
            }
            lappend corners $corner
        }
        set expected {{Fast 900mV 0C Model} {Fast 900mV 100C Model}
                      {Slow 900mV 0C Model} {Slow 900mV 100C Model}}
        if {[lsort $corners] ne [lsort $expected]} {error "Expected four HawkEye timing corners, found: $corners"}
    } finally {
        close $table
        close $failing
        close $pair_worst
        close $issues
    }
    if {$errors} {error "$errors named HIP checks failed. The related-clock census completed."}
    puts "P4_C8_HIP_CAPTURE_AUDIT_COMPLETE corners=[llength $corners] captures=[llength [concat {*}[dict values $bindings]]]"
} finally {
    project_close
}
