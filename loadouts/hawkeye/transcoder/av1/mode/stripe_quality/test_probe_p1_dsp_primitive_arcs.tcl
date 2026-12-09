# Portable command fixture. Node names come from the selected routed cases;
# the primitive edges and timing path responses below are synthetic.
package provide ::quartus::project 1.0
package provide ::quartus::sta 1.0

namespace eval primitive_mock {
    variable fitted_cases [dict create]
    variable objects [dict create]
    variable mode {}
}

proc project_open {args} {}
proc project_close {} {}
proc create_timing_netlist {args} {}
proc read_sdc {} {}
proc update_timing_netlist {} {}
proc get_clocks {args} {return clk125}
proc get_clock_info {args} {return 8.0}
proc get_available_operating_conditions {} {return slow}
proc get_operating_conditions_info {args} {return "Slow 900mV 100C Model"}
proc set_operating_conditions {args} {}
proc get_collection_size {objects} {llength $objects}
proc foreach_in_collection {var objects body} {uplevel 1 [list foreach $var $objects $body]}

proc primitive_mock::prepare {input} {
    variable fitted_cases
    variable objects
    set file [open $input r]
    gets $file
    while {[gets $file line] >= 0} {
        lassign [split $line \t] label macro site
        if {$site eq ""} {set site "MPDSP_X900_Y900_N[dict size $fitted_cases]"}
        dict set fitted_cases $label [list $macro $site]
        foreach {tag suffix} {reg0 ~reg0 reg1 ~reg1 other ~reg2 alt ~reg0DUPLICATE middle |multiply bypass |bypass
                              input {|ay[18]} output {|resulta[23]} in_clock {|clk[0]} out_clock {|clk[1]}} {
            dict set objects "$label/$tag" "$macro$suffix"
        }
        dict set objects "$label/external_in" "$label|source"
        dict set objects "$label/external_out" "$label|capture"
    }
    close $file
}

proc get_registers {option patterns} {
    if {$option ne "-nowarn"} {error "Unexpected register option"}
    set found {}
    dict for {node name} $primitive_mock::objects {
        foreach pattern $patterns {
            if {![string match $pattern $name]} {continue}
            lappend found $node
            lassign [split $node /] label tag
            if {$tag eq "reg0"} {lappend found "$label/alt"}
            break
        }
    }
    return $found
}

proc get_node_info {property object} {
    lassign [split $object /] label tag
    switch -- $property {
        -name {
            if {$tag eq "canonical-reg0"} {set object "$label/reg0"}
            return [dict get $primitive_mock::objects $object]
        }
        -cell {return $label}
        -fanout_edges {
            return [switch -- $tag {
                reg0 {list "$label/start" "$label/extra-register" "$label/outside" "$label/clock"}
                middle {
                    if {$primitive_mock::mode eq "no-graph"} {list} else {list "$label/finish"}
                }
                other {list "$label/other-path"}
                bypass {list "$label/bypass-path"}
                default {list}
            }]
        }
        default {error "Unexpected node property $property"}
    }
}

proc get_cell_info {property cell} {
    lassign [dict get $primitive_mock::fitted_cases $cell] macro site
    switch -- $property {
        -name {return $macro}
        -location {return $site}
        -wysiwyg_type {return twentynm_mac}
        -buried_regs {return [list "$cell/reg0" "$cell/reg1" "$cell/other"]}
        -buried_nodes {return [list "$cell/middle"]}
        -pins {return [list "$cell/input" "$cell/output" "$cell/in_clock" "$cell/out_clock"]}
        default {error "Unexpected cell property $property"}
    }
}

proc get_edge_info {property args} {
    lassign [split [lindex $args end] /] label tag
    lassign [dict get {
        start {reg0 middle combinational}
        finish {middle reg1 synchronous}
        extra-register {reg0 other synchronous}
        other-path {other reg1 synchronous}
        outside {reg0 bypass combinational}
        bypass-path {bypass reg1 synchronous}
        clock {reg0 reg1 clock}
    } $tag] source destination type
    switch -- $property {
        -type {return $type}
        -src {return "$label/$source"}
        -dst {return "$label/$destination"}
        -is_disabled {
            if {$primitive_mock::mode eq "graph-unavailable"} {error "Synthetic graph access failure"}
            return [expr {$tag eq "finish" && $primitive_mock::mode eq "disabled"}]
        }
        -delay_type {return cell}
        -delay {
            if {[lindex $args 1] ne "-rr"} {error "Expected rising-to-rising edge measure"}
            return [expr {[lindex $args 0] eq "-min" ? 0.125 : 0.250}]
        }
        default {error "Unexpected edge property $property"}
    }
}

proc get_timing_paths {args} {
    set source {}
    set destination {}
    foreach {flag name} {-from source -to destination} {
        set index [lsearch -exact $args $flag]
        if {$index >= 0} {
            set $name [lindex $args [expr {$index + 1}]]
            get_node_info -name [set $name]
        }
    }
    lassign [split [expr {$source ne "" ? $source : $destination}] /] label tag
    set internal [expr {$source eq "$label/reg0" && $destination eq "$label/reg1"}]
    if {$internal} {
        if {$primitive_mock::mode in {absent no-graph} ||
            (($primitive_mock::mode eq "disabled") != ("-false_path" in $args))} {return {}}
        return [list [list $source $destination internal]]
    }
    if {$destination eq "$label/reg0" && $source eq ""} {
        switch -- $primitive_mock::mode {
            canonical-name {set destination "$label/canonical-reg0"}
            endpoint-mismatch {set destination "$label/alt"}
            query-error {error "Synthetic ingress query failure"}
        }
        return [list [list "$label/external_in" $destination ingress]]
    }
    if {$source eq "$label/reg1" && $destination eq ""} {return [list [list $source "$label/external_out" egress]]}
    error "Unexpected primitive endpoint pair $source -> $destination"
}

proc get_path_info {property path} {
    lassign $path source destination role
    set label [lindex [split $source /] 0]
    set site [lindex [dict get $primitive_mock::fitted_cases $label] 1]
    switch -- $property {
        -from {return $source}
        -to {return $destination}
        -slack {return 0.75}
        -arrival_points {
            if {$role eq "ingress"} {return [list [list "$label/input" $site]]}
            if {$primitive_mock::mode eq "wrong-site"} {set site MPDSP_X0_Y0_N0}
            return [list [list "$label/output" $site] [list "$label/out_clock" $site]]
        }
        -required_points {return [list [list "$label/in_clock" $site]]}
        default {error "Unexpected timing path property $property"}
    }
}

proc get_point_info {property point} {
    switch -- $property {
        -node {return [lindex $point 0]}
        -location {return [lindex $point 1]}
        default {error "Unexpected timing point property $property"}
    }
}

proc report_exceptions {args} {
    if {"-false_path" ni $args} {error "The exception diagnostic lost the false-path switch"}
    report_timing {*}$args
}

proc report_timing {args} {
    set file [open [lindex $args end] {WRONLY CREAT EXCL}]
    puts $file $args
    close $file
}

proc primitive_mock::contents {path} {
    set file [open $path r]
    try {return [read $file]} finally {close $file}
}

proc primitive_mock::run {script input scratch scenario} {
    global quartus
    variable mode $scenario
    variable fitted_cases
    set output [file join $scratch $scenario]
    set quartus(args) [list hawkeye_prores_av1_fit $input $output]
    set rejected [catch {source $script} message]
    set count [dict size $fitted_cases]
    set paths [contents [file join $output paths.tsv]]
    set cells [contents [file join $output cells.tsv]]
    set edges [contents [file join $output edges.tsv]]
    if {$scenario eq "graph-unavailable"} {
        if {!$rejected || [string first "$count unresolved DSP primitive checks" $message] != 0 ||
            [regexp -all {\ttimed\t} $paths] != 6 * $count ||
            [regexp -all {graph query unavailable: Synthetic graph access failure} $cells] != $count} {
            error "Graph failure erased independent path evidence or passed: $message"
        }
        return
    }
    set passing [expr {$scenario in {timed canonical-name}}]
    set expected [dict get {timed timed canonical-name timed absent missing-path disabled false-path no-graph missing-path
                            wrong-site missing-physical-witness endpoint-mismatch endpoint-mismatch query-error query-error} $scenario]
    set walk [dict get {timed {1 1} canonical-name {1 1} absent {1 1} disabled {0 1} no-graph {0 0} wrong-site {1 1}
                        endpoint-mismatch {1 1} query-error {1 1}} $scenario]
    set expected_count [expr {$passing ? 6 * $count : 2 * $count}]
    if {$rejected == $passing ||
        ($rejected && [string first "$expected_count unresolved DSP primitive checks" $message] != 0) ||
        [regexp -all "\t$expected\t" $paths] != $expected_count ||
        [regexp -all "\t[join $walk \t]\tbound" $cells] != $count ||
        [string first "|bypass\t" $edges] >= 0 || [string first "\tclock\t" $edges] >= 0} {
        error "Primitive coverage case $scenario differed: $message\n[lindex [split $cells \n] 1]"
    }
    if {$scenario in {endpoint-mismatch query-error} && [regexp -all {\ttimed\t} $paths] != 4 * $count} {
        error "One failing ingress erased independent internal and egress records"
    }
}

if {[llength $argv] != 1} {error "Pass the generated primitive-cases.tsv"}
set input [file normalize [lindex $argv 0]]
set script [file join [file dirname [file normalize [info script]]] probe_p1_dsp_primitive_arcs.tcl]
set temp [file tempfile scratch]
close $temp
file delete $scratch
file mkdir $scratch
try {
    primitive_mock::prepare $input
    foreach scenario {timed absent disabled no-graph wrong-site graph-unavailable canonical-name endpoint-mismatch query-error} {
        primitive_mock::run $script $input $scratch $scenario
    }
    puts "P1_DSP_PRIMITIVE_FIXTURE_PASS cases=9 macros=[dict size $primitive_mock::fitted_cases]"
} finally {file delete -force $scratch}
