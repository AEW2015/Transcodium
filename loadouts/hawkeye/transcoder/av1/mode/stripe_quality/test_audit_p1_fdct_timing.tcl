# Portable Tcl fixture for the forward-DCT audit. All timing values are synthetic.
package provide ::quartus::project 1.0
package provide ::quartus::sta 1.0

namespace eval fixture {
    variable mode
    variable nodes
    variable corner
}

proc fixture::prefix {scope} {
    lassign [split $scope -] tile plane
    return [format {codec_region|codec|stage|source|stripe_encoder|packet|frame_encoder|tiles[%d].engine|tile|%s|engine|scanned|reconstruction|transform|encode_transform|transform|core|forward.butterfly} [string index $tile end] $plane]
}

proc fixture::set_nodes {test path} {
    variable mode $test
    variable nodes {}
    set aliases {}
    foreach scope {tile0-luma tile0-chroma tile1-luma tile1-chroma} {
        set p [prefix $scope]
        foreach {suffix role} {
            {issue_slot[0]} slot
            {issue_stage[0]} issue
            {butterflies[5].coefficients[0][15]} state
            {selected_vector[5][15]} vector
            {selected_stage[0]~DUPLICATE} stage
            {butterflies[5].operand_a[15]~_Duplicate4} operands
            {butterflies[16].operand_weight_a[0]~_Duplicate65DUPLICATE} operands
            {butterflies[5].operand_weight_b[10]} operands
            {butterflies[5].result_linear[15]} linear
        } {
            dict set nodes "$p|$suffix" [list $scope $role]
        }
        if {[string match *chroma $scope]} {
            dict set nodes "$p|selected_cos13" [list $scope stage]
        }
        if {$test eq "aliases"} {
            set operand "$p|mult_14~DATAOUTA0~reg"
            set sum "$p|add_14~DATAOUTA0~reg"
            dict set nodes $operand [list $scope operands]
            dict set nodes $sum [list $scope sum]
            lappend aliases [list $scope operands $operand] [list $scope sum $sum]
        } else {
            dict set nodes [format {%s|butterflies[5].result_sum[15]} $p] [list $scope sum]
        }
        # Close names belonging to the old or inverse datapaths must be ignored.
        dict set nodes [format {%s|out_coeff[5][15]} $p] [list $scope old]
        set inverse [string map {forward.butterfly inverse.butterfly} $p]
        dict set nodes [format {%s|butterflies[5].result_sum[15]} $inverse] [list $scope inverse]
    }
    switch -- $test {
        wrong-alias {
            lappend aliases [list tile1-chroma sum "[prefix tile0-chroma]|add_14~DATAOUTA0~reg"]
        }
        missing-alias {
            lappend aliases [list tile1-chroma sum "[prefix tile1-chroma]|add_999~DATAOUTA0~reg"]
        }
        wildcard-alias {
            lappend aliases [list tile1-chroma sum "[prefix tile1-chroma]|add_*"]
        }
        duplicate-alias {
            set same "[prefix tile1-chroma]|add_14~DATAOUTA0~reg"
            lappend aliases [list tile1-chroma operands $same] [list tile1-chroma sum $same]
        }
        wrong-duplicate-suffix {
            set node [format {%s|butterflies[16].operand_weight_a[0]~_Duplicate65DUPLICATED} [prefix tile0-luma]]
            dict set nodes $node {tile0-luma operands}
        }
        wrong-duplicate-signal {
            set node [format {%s|butterflies[16].operand_weight_acc[0]~_Duplicate65DUPLICATE} [prefix tile0-luma]]
            dict set nodes $node {tile0-luma operands}
        }
    }
    if {[llength $aliases] == 0} {return ""}
    set alias_path [file join $path aliases.tsv]
    set file [open $alias_path {WRONLY CREAT EXCL}]
    try {
        puts $file "scope\trole\tnode"
        foreach row $aliases {puts $file [join $row \t]}
    } finally {
        close $file
    }
    return $alias_path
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
proc get_available_operating_conditions {} {
    return {{Slow 900mV 100C Model} {Slow 900mV 0C Model} {Fast 900mV 100C Model} {Fast 900mV 0C Model}}
}
proc set_operating_conditions {corner} {set fixture::corner $corner}
proc get_operating_conditions_info {flag corner} {return $corner}
proc get_node_info {flag node} {return $node}

proc get_registers {option patterns} {
    if {$option ne "-nowarn"} {error "Unexpected register option $option"}
    set found {}
    foreach node [dict keys $fixture::nodes] {
        foreach pattern $patterns {
            if {[string match $pattern $node]} {
                lappend found $node
                break
            }
        }
    }
    return $found
}

proc get_timing_paths {args} {
    set from [lindex $args [expr {[lsearch -exact $args -from] + 1}]]
    set to [lindex $args [expr {[lsearch -exact $args -to] + 1}]]
    set slow_setup [expr {"-setup" in $args && $fixture::corner eq "Slow 900mV 100C Model"}]
    foreach start $from {
        lassign [dict get $fixture::nodes $start] scope launch
        foreach end $to {
            lassign [dict get $fixture::nodes $end] other capture
            if {$scope ne $other} {error "Fixture saw a cross-scope timing request"}
            set selected [expr {$scope eq "tile1-chroma" && $slow_setup}]
            if {$selected && $fixture::mode eq "bypass" && $launch eq "issue" && $capture eq "state"} {
                return [list [list $start $end 0.4]]
            }
            if {[list $launch $capture] ni {
                {slot vector} {state vector} {vector operands} {stage operands}
                {operands sum} {operands linear} {sum state} {linear state}
            }} {continue}
            if {$selected && $launch eq "operands" && $capture eq "sum"} {
                if {$fixture::mode eq "missing-path"} {return {}}
                if {$fixture::mode eq "negative"} {return [list [list $start $end -0.125]]}
            }
            return [list [list $start $end 1.125]]
        }
    }
    return {}
}

proc get_path_info {option path} {
    switch -- $option {
        -from {return [lindex $path 0]}
        -to {return [lindex $path 1]}
        -slack {return [lindex $path 2]}
        -data_delay {return 1.8}
        -num_logic_levels {return 3}
        default {error "Unknown path option $option"}
    }
}

proc report_timing {args} {
    set file [open [lindex $args end] {WRONLY CREAT EXCL}]
    puts $file $args
    close $file
}

proc fixture::run_case {audit root test error_contains rows reports} {
    global quartus
    set dir [file join $root $test]
    file mkdir $dir
    set alias_path [set_nodes $test $dir]
    set output [file join $dir report]
    set quartus(args) [list hawkeye_prores_av1_fit $output]
    if {$alias_path ne ""} {lappend quartus(args) $alias_path}
    set failed [catch {source $audit} message]
    if {$error_contains eq ""} {
        if {$failed} {error "$test unexpectedly failed: $message"}
    } elseif {!$failed || [string first $error_contains $message] < 0} {
        error "$test did not reject the expected case: $message"
    }
    if {$rows == 0} {return}
    set file [open [file join $output paths.tsv] r]
    set paths [split [string trimright [read $file] \n] \n]
    close $file
    if {[llength $paths] != $rows + 1 || [llength [glob -nocomplain -directory $output *.rpt]] != $reports} {
        error "$test has incorrect timing record or report coverage"
    }
    set key [join {tile1-chroma-operands-to-dsp-sum {Slow 900mV 100C Model} setup} \t]
    set target [lsearch -inline -glob $paths "$key*"]
    set expected pass
    if {$test eq "missing-path"} {set expected missing-path}
    if {$test eq "negative"} {set expected negative-slack}
    if {[lindex [split $target \t] 5] ne $expected} {error "$test has the wrong measured chroma verdict"}
    if {$test eq "aliases" && [string first {add_14~DATAOUTA0~reg} $target] < 0} {
        error "The reported chroma path did not capture at the exact DSP alias"
    }
    set file [open [file join $output nodes.tsv] r]
    set nodes [read $file]
    close $file
    set duplicated [format {%s|butterflies[16].operand_weight_a[0]~_Duplicate65DUPLICATE} [prefix tile0-luma]]
    if {[string first [join [list tile0-luma operands logical $duplicated] \t] $nodes] < 0} {
        error "The observed chained duplicate is missing from the exact register inventory"
    }
    if {$test eq "bypass" && [lsearch -glob $paths {tile1-chroma-issue-to-state*stage-bypass*}] < 0} {
        error "The bypass case did not record the uncut chroma path"
    }
}

set audit [file join [file dirname [file normalize [info script]]] audit_p1_fdct_timing.tcl]
set fixture_temp [file tempfile root]
close $fixture_temp
file delete $root
file mkdir $root
try {
    fixture::run_case $audit $root logical {} 256 256
    fixture::run_case $audit $root aliases {} 256 256
    fixture::run_case $audit $root missing-path {1 forward-DCT checks failed} 256 255
    fixture::run_case $audit $root negative {1 forward-DCT checks failed} 256 256
    fixture::run_case $audit $root bypass {1 forward-DCT checks failed} 257 256
    fixture::run_case $audit $root wrong-alias {DSP alias escaped tile1-chroma} 0 0
    fixture::run_case $audit $root missing-alias {Missing exact fitted alias for tile1-chroma sum} 0 0
    fixture::run_case $audit $root wildcard-alias {Expected an exact forward-DCT operand or sum alias} 0 0
    fixture::run_case $audit $root duplicate-alias {Duplicate DSP alias} 0 0
    fixture::run_case $audit $root wrong-duplicate-suffix {Unexpected tile0-luma operands register} 0 0
    fixture::run_case $audit $root wrong-duplicate-signal {Unexpected tile0-luma operands register} 0 0
    puts "P1_FDCT_TCL_FIXTURE_PASS cases=11 required-path-checks=256"
} finally {
    file delete -force $root
}
