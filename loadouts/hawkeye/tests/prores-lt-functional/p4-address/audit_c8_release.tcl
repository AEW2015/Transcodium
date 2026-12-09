package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] ni {2 3}} {
    error "Usage: quartus_sta -t audit_c8_release.tcl project report_directory ?shared?"
}
lassign $quartus(args) project output receive_profile
if {$receive_profile ni {{} shared}} {error "Unknown P4 receive capture profile"}
set output [file normalize $output]
file mkdir $output

# Keep physical copies in the timing collection and record every exact match.
# The wildcard accommodates fitted copies and the indexed RX bit. Exact
# hierarchy and a fitter duplication suffix are checked on every result.
proc bind_release_nodes {table label logical_names} {
    set patterns {}
    foreach logical $logical_names {
        lappend patterns "[string map {{[} ? {]} ?} $logical]*"
    }
    set nodes [get_registers -nowarn $patterns]
    if {[get_collection_size $nodes] == 0} {error "No routed registers matched $label: $logical_names"}
    set names {}
    foreach_in_collection node $nodes {
        set name [get_node_info -name $node]
        set matched 0
        foreach logical $logical_names {
            if {[string first $logical $name] != 0} {continue}
            set suffix [string range $name [string length $logical] end]
            if {$suffix ne "" && ![regexp {^~DUPLICATE(_?[0-9]+)?$} $suffix]} {continue}
            puts $table [join [list $label $logical $name $suffix] \t]
            set matched 1
            break
        }
        if {!$matched} {error "Unexpected fitted register $name for $label"}
        lappend names $name
    }
    return [list $nodes $names]
}

proc report_release_group {table label clock from to corner index output} {
    lassign $from launch launch_names
    lassign $to capture capture_names
    set violations 0
    foreach check {setup hold} {
        set flags [list -$check -from_clock $clock -to_clock $clock -from $launch -to $capture -npaths 1]
        set paths [get_timing_paths {*}$flags]
        if {[get_collection_size $paths] != 1} {error "Missing $label $check path at $corner"}
        set report "$label-$index-$check.rpt"
        foreach_in_collection path $paths {
            set source [get_node_info -name [get_path_info -from $path]]
            set target [get_node_info -name [get_path_info -to $path]]
            if {$source ni $launch_names || $target ni $capture_names} {
                error "Unexpected $label $check path at $corner: $source -> $target"
            }
            set slack [get_path_info -slack $path]
            if {$slack < 0} {incr violations}
            puts $table [join [list $label $corner $check [llength $launch_names] [llength $capture_names] \
                $slack [get_path_info -data_delay $path] \
                [get_path_info -num_logic_levels $path] $source $target $report] \t]
        }
        report_timing {*}$flags -detail full_path -file [file join $output $report]
    }
    return $violations
}

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set core [get_clocks -nowarn {pcie|endpoint|native_hip|wys~CORE_CLK_OUT}]
    if {[get_collection_size $core] != 1} {error "Expected one native PCIe application clock"}
    foreach_in_collection clock $core {
        if {[get_clock_info -period $clock] != 4.0} {error "Expected a 250 MHz native PCIe clock"}
    }

    set parent {payload_dma|bulk_download}
    set child_states {}
    foreach state {IDLE READ WAIT_DATA SEND_FIRST SEND_LAST MARKER COMPLETE QUARANTINE} {
        lappend child_states $parent|download|state.$state
    }
    set nodes [open [file join $output nodes.tsv] {WRONLY CREAT EXCL}]
    try {
        puts $nodes "group\tlogical_node\tfitted_node\tfitter_suffix"
        if {$receive_profile eq "shared"} {
            set eop [bind_release_nodes $nodes rx-eop {pcie|shared_rx_capture.eop_q}]
            set sample [bind_release_nodes $nodes rx-sample-29 {{pcie|shared_rx_capture.data_q[29]}}]
        } else {
            set eop [bind_release_nodes $nodes rx-eop {pcie|application|rx_eop_q}]
            set sample [bind_release_nodes $nodes rx-sample-29 {{pcie|application|rx_sample[29]}}]
        }
        set wait_ack [bind_release_nodes $nodes outer-wait-ack [list $parent|state.WAIT_ACK]]
        set release [bind_release_nodes $nodes outer-release [list $parent|state.RELEASE]]
        set child_idle [bind_release_nodes $nodes child-idle [list $parent|download|state.IDLE]]
        set child [bind_release_nodes $nodes child-completion-fsm $child_states]
    } finally {
        close $nodes
    }
    set groups [list \
        [list rx-eop-to-wait-ack $eop $wait_ack] \
        [list rx-eop-to-release $eop $release] \
        [list rx-sample-29-to-wait-ack $sample $wait_ack] \
        [list rx-sample-29-to-release $sample $release] \
        [list release-to-child-idle $release $child_idle] \
        [list release-to-child-completion-fsm $release $child]]

    set table [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
    set violations 0
    try {
        puts $table "group\tcorner\tcheck\tlaunch_count\tcapture_count\tslack_ns\tdata_delay_ns\tlogic_levels\tlaunch\tcapture\treport"
        set corners {}
        foreach_in_collection condition [get_available_operating_conditions] {
            set corner [get_operating_conditions_info -display_name $condition]
            set_operating_conditions $condition
            update_timing_netlist
            foreach group $groups {
                lassign $group label from to
                incr violations [report_release_group $table $label $core $from $to $corner [llength $corners] $output]
            }
            lappend corners $corner
        }
        set expected_corners {{Fast 900mV 0C Model} {Fast 900mV 100C Model}
                              {Slow 900mV 0C Model} {Slow 900mV 100C Model}}
        if {[lsort $corners] ne [lsort $expected_corners]} {error "Expected four HawkEye timing corners, found: $corners"}
    } finally {
        close $table
    }
    if {$violations} {error "$violations P4 release timing paths have negative slack"}
    puts "P4_C8_RELEASE_TIMING_AUDIT_COMPLETE corners=[llength $corners] groups=[llength $groups]"
} finally {
    project_close
}
