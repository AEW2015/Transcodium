package provide ::quartus::project 1.0
package provide ::quartus::sta 1.0

set audit [file join [file dirname [info script]] audit_c8_hip_captures.tcl]
set launch {pcie|endpoint|native_hip|altpcie_a10_hip_pipen1b|wys~pld_clk.reg}
set fixture_corners {{Slow 900mV 100C Model} {Slow 900mV 0C Model} {Fast 900mV 100C Model} {Fast 900mV 0C Model}}
set nodes [dict create link {pcie|link_up_sync} error {payload_dma|rx_sample_error} \
    copy {payload_dma|rx_sample_error~DUPLICATE} rx99 {pcie|application|rx_sample[99]} \
    rx99_copy {pcie|application|rx_sample[99]~DUPLICATE} rx_valid {pcie|application|rx_valid_q} \
    shared_error {pcie|shared_rx_capture.error_q} shared_bar {pcie|shared_rx_capture.bar0_q} \
    shared_data {pcie|shared_rx_capture.data_q[171]}]

proc project_open args {}
proc project_close args {}
proc create_timing_netlist args {}
proc read_sdc args {}
proc update_timing_netlist args {}
proc get_collection_size {items} {return [llength $items]}
proc get_clocks {option name} {return [list $name]}
proc get_clock_info args {return 4.0}
proc get_available_operating_conditions {} {return $::fixture_corners}
proc set_operating_conditions {corner} {set ::fixture_corner $corner}
proc get_operating_conditions_info {option name} {return $name}
proc foreach_in_collection {var vals body} {uplevel 1 [list foreach $var $vals $body]}

proc get_keepers {option query} {
    switch -exact -- $query {
        "pcie|link_up_sync*" {return link}
        "payload_dma|rx_sample_error*" {return {error copy}}
        "payload_dma|rx_sample_error" {error "second lookup matched an ambiguous name"}
        "pcie|application|rx_sample?99?*" {return {rx99 rx99_copy}}
        "pcie|application|rx_valid_q*" {return rx_valid}
        "pcie|shared_rx_capture.error_q*" {return shared_error}
        "pcie|shared_rx_capture.bar0_q*" {return shared_bar}
        "pcie|shared_rx_capture.data_q?171?*" {return shared_data}
        default {
            if {$query ne $::launch} {error "unexpected query $query"}
            return hip_launch
        }
    }
}

proc get_timing_paths args {
    if {[lsearch -exact $args -from_clock] >= 0} {
        if {[lsearch -exact $args -less_than_slack] >= 0} {return neg}
        return worst
    }
    set target [lindex $args [expr {[lsearch -exact $args -to] + 1}]]
    if {$::missing && $target eq "copy" && $::fixture_corner eq [lindex $::fixture_corners 1] && [lindex $args 0] eq "-hold"} {
        return {}
    }
    return [list $target]
}

proc get_node_info {option node} {
    if {$node eq "hip_launch"} {return $::launch}
    if {[dict exists $::nodes $node]} {return [dict get $::nodes $node]}
    return $node
}

proc get_path_info {option path} {
    switch -exact -- $option {
        -from {return hip_launch}
        -to {return $path}
        -slack {return [expr {$path eq "neg" ? -0.023 : 0.100}]}
        -data_delay {return 3.900}
        -num_logic_levels {return 1}
        default {error "unexpected path option $option"}
    }
}

proc report_timing args {}

proc rows {path} {
    set f [open $path r]
    try {return [llength [split [string trimright [read $f] \n] \n]]} finally {close $f}
}

set f [file tempfile temp_root]
close $f
file delete $temp_root
file mkdir $temp_root
try {
    foreach scenario {normal missing residual shared} {
        set ::missing [expr {$scenario eq "missing"}]
        set directory [file join $temp_root $scenario]
        set quartus(args) [list fixture $directory]
        if {$scenario eq "residual"} {
            lappend quartus(args) {{pcie|application|rx_sample[99]} {pcie|application|rx_valid_q}}
        } elseif {$scenario eq "shared"} {
            lappend quartus(args) {{pcie|shared_rx_capture.error_q} {pcie|shared_rx_capture.bar0_q}
                {pcie|application|rx_valid_q} {pcie|shared_rx_capture.data_q[171]}}
        }
        set failed [catch {source $audit} diagnostic]
        if {$failed != $::missing || ($failed && ![string match {*related-clock census completed*} $diagnostic]) ||
            [rows [file join $directory clock-pair-failing.tsv]] != 9 ||
            [rows [file join $directory clock-pair-worst.tsv]] != 9 ||
            [rows [file join $directory binding-issues.tsv]] != 1 + $::missing ||
            [rows [file join $directory paths.tsv]] != ($scenario eq "residual" ? 49 : $scenario eq "shared" ? 41 : 25 - $::missing)} {
            error "unexpected named binding or four-corner census result: $diagnostic"
        }
    }
} finally {
    file delete -force $temp_root
}
puts "P4_C8_HIP_AUDIT_FIXTURE_PASS cases=4 corners=4"
