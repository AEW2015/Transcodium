package provide ::quartus::project 1.0
package provide ::quartus::sta 1.0

proc project_open {args} {}
proc project_close {} {}
proc create_timing_netlist {args} {}
proc read_sdc {} {}
proc update_timing_netlist {} {}
proc set_operating_conditions {args} {}
proc get_clocks {args} {return {clk_125m}}
proc get_clock_info {args} {return 8.0}
proc get_collection_size {nodes} {return [llength $nodes]}
proc get_node_info {flag name} {return $name}
proc get_operating_conditions_info {flag condition} {return $condition}
proc get_available_operating_conditions {} {
    return {{Slow 900mV 100C Model} {Slow 900mV 0C Model} {Fast 900mV 100C Model} {Fast 900mV 0C Model}}
}
proc foreach_in_collection {var nodes body} {
    uplevel 1 [list foreach $var $nodes $body]
}
proc get_keepers {flag pattern} {
    set result {}
    foreach node $::ram_nodes {
        if {[string match $pattern $node]} {lappend result $node}
    }
    return $result
}
proc get_registers {flag patterns} {
    set result {}
    foreach node $::capture_nodes {
        foreach pattern $patterns {
            if {[string match $pattern $node]} {
                if {$::case ne "missing" || $node ni $::missing_nodes} {lappend result $node}
                break
            }
        }
    }
    return $result
}
proc flag {query name} {
    return [lindex $query [expr {[lsearch -exact $query $name] + 1}]]
}
proc get_timing_paths {args} {
    set from [lindex [flag $args -from] 0]
    set to [lindex [flag $args -to] 0]
    set bypass [expr {$from in $::ram_nodes && $to in $::ram_nodes}]
    if {$bypass && $::case ne "bypass"} {return {}}
    return [list [list $from $to]]
}
proc get_path_info {property arc} {
    lassign $arc from to
    switch -- $property {
        -from {return $from}
        -to {return $to}
        -slack {return [expr {$::case eq "negative" ? -0.050 : 0.150}]}
        -data_delay {return 1.250}
        default {error "Unexpected path property $property"}
    }
}
proc report_timing {args} {
    set file [open [flag $args -file] w]
    puts $file "Simulated timing API fixture"
    close $file
}
proc run_audit {audit evidence} {
    set quartus(args) [list hawkeye_prores_av1_fit $evidence]
    source $audit
}

if {[llength $argv] != 1} {error "Usage: tclsh test_audit_q116_chroma_capture.tcl fresh_directory"}
set output [file normalize [lindex $argv 0]]
if {[file exists $output]} {error "The fixture directory must be fresh"}
file mkdir $output
set audit [file join [file dirname [file normalize [info script]]] audit_q116_chroma_capture.tcl]
set stripe {codec_region|codec|stage|source|stripe_encoder}
set ram_nodes {}
set capture_nodes {}
set missing_nodes {}
foreach tile {0 1} {
    set core [format {%s|packet|frame_encoder|tiles[%d].engine|tile|chroma|engine|scanned|reconstruction|transform|encode_transform|transform|core} $stripe $tile]
    lappend ram_nodes [format {%s|buffer|tiles[%d].banks[0].mem_rtl_rtl_0|auto_generated|ram_block1a210~reg0} $stripe $tile]
    lappend ram_nodes [format {%s|memories[15].storage_rtl_rtl_0|auto_generated|ram_block1a19~reg0} $core]
    for {set lane 0} {$lane < 4} {incr lane} {
        for {set bit 0} {$bit < 9} {incr bit} {
            set node [format {%s|chroma_capture.residual_q[%d][%d]} $core $lane $bit]
            lappend capture_nodes $node
            if {$tile == 1 && $lane == 3 && $bit == 8} {lappend missing_nodes $node}
        }
    }
}
foreach {case expected} {pass {} negative {timing or bypass checks failed} bypass {timing or bypass checks failed} missing {Missing fitted stripe RAM}} {
    set evidence [file join $output $case]
    set caught [catch {run_audit $audit $evidence} message]
    if {$expected eq ""} {
        if {$caught} {error $message}
        set log [open [file join $evidence paths.tsv] r]
        set rows [split [string trim [read $log]] \n]
        close $log
        if {[llength $rows] != 33} {error "Expected 32 audited paths plus header"}
    } elseif {!$caught || [string first $expected $message] < 0} {
        error "Expected $case rejection, received $message"
    }
}
puts "P1_CHROMA_CAPTURE_FIXTURE_PASS cases=4"
