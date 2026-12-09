# Portable binding fixture. The selected registers are real names from a focus
# file, while the timing returned by the fixture is synthetic.
package provide ::quartus::project 1.0
package provide ::quartus::sta 1.0

namespace eval focus_test {
    variable cases {}
    variable registers {}
    variable pins {}
    variable mode {}
    variable unrelated {codec_region|different_datapath|candidate[0]}
    variable neighbors {}
}

proc project_open {args} {}
proc project_close {} {}
proc create_timing_netlist {args} {}
proc read_sdc {} {}
proc update_timing_netlist {} {}
proc get_clocks {args} {return clk_125m}
proc get_clock_info {args} {return 8.0}
proc get_collection_size {items} {llength $items}
proc foreach_in_collection {var items body} {uplevel 1 [list foreach $var $items $body]}
proc get_available_operating_conditions {} {return [list {Slow 900mV 100C Model}]}
proc get_operating_conditions_info {flag condition} {return $condition}
proc set_operating_conditions {condition} {}
proc get_node_info {flag node} {
    if {$flag ne "-name" || [string first @node: $node] != 0} {error "Expected one opaque timing node object: $node"}
    return [string range $node 6 end]
}

proc focus_test::filtered {nodes patterns} {
    set collection {}
    foreach node $nodes {
        foreach pattern $patterns {
            if {[string match $pattern $node]} {
                lappend collection $node
                break
            }
        }
    }
    return $collection
}

proc get_registers {option patterns} {
    if {$option ne "-nowarn"} {error "unexpected get_registers flag"}
    set collection [focus_test::filtered $focus_test::registers $patterns]
    dict for {operand neighbor} $focus_test::neighbors {
        if {[focus_test::filtered [list $operand] $patterns] ne ""} {
            # Reproduce TimeQuest's expansion to a duplicate in another
            # butterfly lane, even when the names do not match the same glob.
            lappend collection $neighbor
            if {$focus_test::mode eq "neighbor-only" && $operand eq [lindex [lindex $focus_test::cases 0] 1]} {
                set collection [lsearch -all -inline -not -exact $collection $operand]
            }
        }
    }
    return [lmap name $collection {format @node:%s $name}]
}

proc get_pins {option patterns} {
    if {$option ne "-nowarn"} {error "unexpected get_pins flag"}
    return [lmap name [focus_test::filtered $focus_test::pins $patterns] {format @node:%s $name}]
}

proc get_timing_paths {args} {
    set from_index [lsearch -exact $args -from]
    set to_index [lsearch -exact $args -to]
    set from {}
    set to {}
    if {$from_index >= 0} {set from [get_node_info -name [lindex $args [expr {$from_index + 1}]]]}
    if {$to_index >= 0} {set to [get_node_info -name [lindex $args [expr {$to_index + 1}]]]}
    if {$from_index >= 0 && $to_index >= 0 && ("-from_clock" ni $args || "-to_clock" ni $args)} {
        error "a mandatory or control query lost its codec clocks"
    }
    dict for {operand neighbor} $focus_test::neighbors {
        if {$neighbor eq $from || $neighbor eq $to} {error "wildcard neighbor reached a timing query: $neighbor"}
    }
    foreach row $focus_test::cases {
        lassign $row launch operand sum state
        if {$launch eq $from && $operand eq $to} {return [list [list $launch $operand 0.25]]}
        if {$sum eq $from && $state ne "" && $state eq $to} {return [list [list $sum $state 0.125]]}
        if {$operand eq $from && $sum eq $to && $focus_test::mode ne "absent-internal-arc"} {
            return [list [list $operand $sum 0.375]]
        }
        if {$from eq "" && $sum eq $to} {return [list [list $focus_test::unrelated $sum 0.625]]}
        if {$to eq "" && $sum eq $from} {return [list [list $sum $focus_test::unrelated 0.25]]}
    }
    return {}
}

proc get_path_info {option path} {
    switch -- $option {
        -from {return [format @node:%s [lindex $path 0]]}
        -to {return [format @node:%s [lindex $path 1]]}
        -slack {return [lindex $path 2]}
        -data_delay {return 1.25}
        default {error "unexpected path property $option"}
    }
}

proc report_timing {args} {
    set file [open [lindex $args end] {WRONLY CREAT EXCL}]
    puts $file $args
    close $file
}

proc focus_test::prepare {focus} {
    variable cases
    variable registers
    variable pins
    variable neighbors
    set cases {}
    set registers {}
    set pins {}
    set neighbors {}
    set file [open $focus r]
    gets $file
    while {[gets $file line] >= 0} {
        lassign [split $line \t] label macro site launch operand input_pin sum state output_pin operands sums
        if {$sum eq ""} {
            set sum [string map {.operand_b .result_sum} $operand]
        }
        lappend registers $launch $operand $sum
        if {$state ne ""} {lappend registers $state}
        lappend pins $input_pin
        if {$output_pin ne ""} {lappend pins $output_pin}
        lappend cases [list $launch $operand $sum $state]
        set neighbor [regsub {butterflies\[\d+\]\.operand.*$} $operand {butterflies[20].operand_weight_b[9]~_Duplicate6}]
        if {$neighbor eq $operand || $neighbor in [split $operands ,]} {error "Expected an outside-lane duplicate in the test"}
        dict set neighbors $operand $neighbor
    }
    close $file
    set registers [lsort -unique $registers]
}

proc focus_test::run {probe focus root case} {
    global quartus
    variable mode $case
    variable cases
    variable unrelated
    set output [file join $root $case]
    set quartus(args) [list hawkeye_prores_av1_fit $focus $output]
    set rejected [catch {source $probe} status]
    set count [llength $cases]
    set missing_arcs [expr {$case eq "absent-internal-arc" ? 2 * $count : 0}]
    set missing_registers [expr {$case eq "neighbor-only" ? 1 : 0}]
    set failures [expr {$missing_arcs + $missing_registers}]
    if {$failures != 0} {
        if {!$rejected || [string first "$failures focused mandatory paths" $status] < 0} {error "missing arcs or exact registers escaped: $status"}
    } elseif {$rejected} {error "valid directed paths failed: $status"}
    set table [open [file join $output arcs.tsv] r]
    set results [read $table]
    close $table
    set bound [expr {$count - $missing_registers}]
    set absent_egress [llength [lsearch -all -index 3 -exact $cases {}]]
    if {[regexp -all {mandatory\tmissing-path} $results] != $missing_arcs ||
        [regexp -all {mandatory\tmissing-exact-witness-register} $results] != $missing_registers ||
        [regexp -all {control\tobserved} $results] != 2 * $bound - $absent_egress ||
        [regexp -all {diagnostic\tobserved} $results] != 2 * $bound + $absent_egress ||
        [string first "diagnostic\tobserved\t$unrelated\t" $results] < 0} {
        error "archived controls, observed aliases or unrelated ingress categories were conflated"
    }
}

if {[llength $argv] != 1} {error "Pass the archived focus.tsv generated by prepare_p1_dsp_endpoint_probe.py"}
set focus [file normalize [lindex $argv 0]]
set probe [file join [file dirname [file normalize [info script]]] probe_p1_dsp_endpoints.tcl]
set scratch [file tempfile root]
close $scratch
file delete $root
file mkdir $root
try {
    focus_test::prepare $focus
    focus_test::run $probe $focus $root visible-arc
    focus_test::run $probe $focus $root absent-internal-arc
    focus_test::run $probe $focus $root neighbor-only
    puts "P1_DSP_ENDPOINT_FIXTURE_PASS lanes=[llength $focus_test::cases] cases=3"
} finally {
    file delete -force $root
}
