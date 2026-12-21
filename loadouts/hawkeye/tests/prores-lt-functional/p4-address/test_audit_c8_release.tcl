package provide ::quartus::project 1.0
package provide ::quartus::sta 1.0

set audit [file join [file dirname [info script]] audit_c8_release.tcl]
set fixture_corners {{Slow 900mV 100C Model} {Slow 900mV 0C Model} {Fast 900mV 100C Model} {Fast 900mV 0C Model}}

proc project_open args {}
proc project_close args {}
proc create_timing_netlist args {}
proc read_sdc args {}
proc update_timing_netlist args {}
proc get_clocks {option name} {return [list $name]}
proc get_clock_info args {return 4.0}
proc get_available_operating_conditions {} {return $::fixture_corners}
proc get_operating_conditions_info {option name} {return $name}
proc set_operating_conditions {corner} {set ::fixture_corner $corner}
proc get_collection_size {items} {return [llength $items]}
proc foreach_in_collection {var items body} {uplevel 1 [list foreach $var $items $body]}
proc get_node_info {option node} {return $node}

proc get_registers {option patterns} {
    set matches {}
    foreach pattern $patterns {
        set literal [string trimright $pattern *]
        set literal [string map {{?29?} {[29]}} $literal]
        if {$::shared && [string match {pcie|application|*} $literal]} {error "Unexpected retired RX source $literal"}
        if {!$::shared && [string match {pcie|shared_rx_capture.*} $literal]} {error "Unexpected shared RX source $literal"}
        lappend matches $literal
    }
    return $matches
}

proc get_timing_paths args {
    set from [lindex $args [expr {[lsearch -exact $args -from] + 1}]]
    set to [lindex $args [expr {[lsearch -exact $args -to] + 1}]]
    set failing [expr {$::violate && [lindex $args 0] eq "-setup" &&
        $::fixture_corner eq [lindex $::fixture_corners 1] &&
        [lindex $from 0] eq {pcie|shared_rx_capture.eop_q} &&
        [lindex $to 0] eq {payload_dma|bulk_download|state.WAIT_ACK}}]
    return [list [list [lindex $from 0] [lindex $to 0] [expr {$failing ? -0.05 : 0.10}]]]
}

proc get_path_info {option path} {
    switch -exact -- $option {
        -from {return [lindex $path 0]}
        -to {return [lindex $path 1]}
        -slack {return [lindex $path 2]}
        -data_delay {return 3.900}
        -num_logic_levels {return 1}
        default {error "Unexpected timing field $option"}
    }
}
proc report_timing args {}

set temp [file tempfile dir]
close $temp
file delete $dir
file mkdir $dir
try {
    foreach variant {private shared negative} {
        set ::shared [expr {$variant ne "private"}]
        set ::violate [expr {$variant eq "negative"}]
        set output [file join $dir $variant]
        set quartus(args) [list fixture $output]
        if {$::shared} {lappend quartus(args) shared}
        set failed [catch {source $audit} diagnostic]
        if {$failed != $::violate || ($failed && ![string match {*negative slack} $diagnostic])} {
            error "Unexpected release audit result for $variant: $diagnostic"
        }
        set table [open [file join $output paths.tsv] r]
        try {set count [llength [split [string trimright [read $table] \n] \n]]} finally {close $table}
        if {$count != 49} {error "Incomplete release timing coverage for $variant"}
    }
} finally {
    file delete -force $dir
}
puts "P4_C8_RELEASE_AUDIT_FIXTURE_PASS cases=3 corners=4"
