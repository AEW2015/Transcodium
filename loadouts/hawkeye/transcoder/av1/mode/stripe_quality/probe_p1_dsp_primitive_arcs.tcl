package require ::quartus::project
package require ::quartus::sta

proc primitive_write {file fields} {
    set clean [lmap field $fields {string map [list "\t" "\\t" "\n" "\\n" "\r" "\\r"] $field}]
    puts $file [join $clean \t]
}

proc primitive_cases {file} {
    set input [open $file r]
    set cases [dict create]
    try {
        if {[gets $input] ne "case\tmacro\tarchived_site"} {error "Expected the checked DSP case table"}
        while {[gets $input line] >= 0} {
            set row [split $line \t]
            lassign $row label macro expected_site
            if {[llength $row] != 3 || [dict exists $cases $label] ||
                ![regexp {^(forward|inverse)-tile([01])-(luma|chroma)-(0|[1-9][0-9]*)$} $label -> direction tile plane lane] ||
                ($expected_site ne "" && ![regexp {^MPDSP_X\d+_Y\d+_N\d+$} $expected_site])} {
                error "Malformed or duplicate DSP case: $label"
            }
            set transform [expr {$direction eq "forward" ? "encode_transform|transform" : "inverse_transform"}]
            set parent [format {codec_region|codec|stage|source|stripe_encoder|packet|frame_encoder|tiles[%d].engine|tile|%s|engine|scanned|reconstruction|transform|%s|core|%s.butterfly|} $tile $plane $transform $direction]
            if {[string first $parent $macro] != 0 ||
                ![regexp {^add_\d+~DATAOUTA0$} [string range $macro [string length $parent] end]]} {
                error "Packed macro escaped its exact transform scope: $macro"
            }
            dict set cases $label [list $macro $expected_site]
        }
    } finally {close $input}
    if {[dict size $cases] == 0 || [dict size $cases] > 192} {error "Expected one to 192 fitted DSP cases"}
    return $cases
}

proc primitive_bind {macro expected_site} {
    set exact [list "$macro~reg0" "$macro~reg1"]
    set nodes [dict create]
    foreach_in_collection node [get_registers -nowarn [lmap name $exact {string map {{[} ? {]} ?} $name}]] {
        set name [get_node_info -name $node]
        if {$name ni $exact} {continue}
        if {[dict exists $nodes $name]} {error "Ambiguous exact DSP primitive $name"}
        dict set nodes $name $node
    }
    if {[dict size $nodes] != 2} {error "Missing exact DSP primitive register in $macro"}
    lassign [lmap name $exact {dict get $nodes $name}] reg0 reg1
    set cell [get_node_info -cell $reg0]
    if {$cell eq "" || $cell ne [get_node_info -cell $reg1] || [get_cell_info -name $cell] ne $macro} {
        error "Exact registers do not belong to the nominated physical DSP $macro"
    }
    set site [get_cell_info -location $cell]
    if {![regexp {^MPDSP_X\d+_Y\d+_N\d+$} $site] || ($expected_site ne "" && $site ne $expected_site)} {
        error "DSP site differs from the expected physical site for $macro: $site"
    }
    set buried [dict create]
    foreach_in_collection node [get_cell_info -buried_regs $cell] {dict set buried $node 1}
    if {![dict exists $buried $reg0] || ![dict exists $buried $reg1]} {
        error "The shared cell does not report both exact registers as buried"
    }
    set local $buried
    foreach property {-buried_nodes -pins} {
        foreach_in_collection node [get_cell_info $property $cell] {dict set local $node 1}
    }
    return [list $reg0 $reg1 $cell $site $buried $local]
}

proc primitive_reaches {source target graph buried include_disabled} {
    set queue [list $source]
    set visited [dict create $source 1]
    for {set index 0} {$index < [llength $queue]} {incr index} {
        set current [lindex $queue $index]
        if {![dict exists $graph $current]} {continue}
        foreach link [dict get $graph $current] {
            lassign $link destination disabled
            if {$disabled && !$include_disabled} {continue}
            if {$destination eq $target} {return 1}
            if {[dict exists $visited $destination] || [dict exists $buried $destination]} {continue}
            dict set visited $destination 1
            lappend queue $destination
        }
    }
    return 0
}

proc primitive_edges {file label reg0 reg1 buried local} {
    set graph [dict create]
    dict for {node _} $local {
        foreach edge [get_node_info -fanout_edges $node] {
            set role [get_edge_info -type $edge]
            if {$role ni {synchronous combinational}} {continue}
            set source [get_edge_info -src $edge]
            set destination [get_edge_info -dst $edge]
            if {$source ne $node || ![dict exists $local $destination]} {continue}
            set disabled [get_edge_info -is_disabled $edge]
            if {$disabled ni {0 1}} {error "Unknown edge disable state in $label"}
            dict lappend graph $source [list $destination $disabled]
            set delays [list]
            foreach sense {-min -max} {
                if {[catch {get_edge_info -delay $sense -rr $edge} delay]} {set delay {}}
                lappend delays $delay
            }
            primitive_write $file [list $label $edge [get_node_info -name $source] [get_node_info -name $destination] \
                $role [get_edge_info -delay_type $edge] $disabled {*}$delays]
        }
    }
    return [list [primitive_reaches $reg0 $reg1 $graph $buried 0] [primitive_reaches $reg0 $reg1 $graph $buried 1]]
}

proc primitive_physical_points {path macro site kind} {
    set pins [dict create]
    foreach role {arrival required} {
        foreach_in_collection point [get_path_info [format {-%s_points} $role] $path] {
            set id [get_point_info -node $point]
            if {$id eq "" || [get_point_info -location $point] ne $site} {continue}
            set name [get_node_info -name $id]
            if {[string first "$macro|" $name] == 0} {
                dict set pins $role [string range $name [expr {[string length $macro] + 1}] end] 1
            }
        }
    }
    if {$kind eq "ingress"} {
        set clock_seen [dict exists $pins required {clk[0]}]
        set pattern {^(ax|ay|az|bx|by|bz)\[\d+\]$}
    } else {
        set clock_seen [dict exists $pins arrival {clk[1]}]
        set pattern {^result(a|b)\[\d+\]$}
    }
    set names {}
    if {[dict exists $pins arrival]} {
        foreach name [dict keys [dict get $pins arrival]] {
            if {[regexp $pattern $name]} {lappend names $name}
        }
    }
    return [list $clock_seen [lsort $names]]
}

proc primitive_query {file output detail label macro site codec reg0 reg1 kind check} {
    set flags [list -$check -from_clock $codec -to_clock $codec -npaths 1 -detail full_path]
    set expected_from {}
    set expected_to {}
    if {$kind eq "internal" || $kind eq "egress"} {
        set expected_from [expr {$kind eq "internal" ? $reg0 : $reg1}]
        lappend flags -from $expected_from
    }
    if {$kind eq "internal" || $kind eq "ingress"} {
        set expected_to [expr {$kind eq "internal" ? $reg1 : $reg0}]
        lappend flags -to $expected_to
    }
    set status timed
    set paths [get_timing_paths {*}$flags]
    if {[get_collection_size $paths] == 0 && $kind eq "internal"} {
        set status false-path
        set paths [get_timing_paths {*}$flags -false_path]
        if {$detail} {
            set exceptions [file join $output "$label-$check-exceptions.rpt"]
            if {[catch {report_exceptions -$check -from $reg0 -to $reg1 -false_path -npaths 1 -file $exceptions} reason]} {
                set log [open $exceptions a]
                puts $log "Exception query unavailable: $reason"
                close $log
            }
        }
    }
    if {[get_collection_size $paths] == 0} {
        primitive_write $file [list $label $kind $check missing-path {} {} {} {} {} {} {}]
        return 0
    }
    if {[get_collection_size $paths] != 1} {error "The focused query returned more than one path"}
    foreach_in_collection path $paths {
        set source [get_path_info -from $path]
        set destination [get_path_info -to $path]
        set launch [get_node_info -name $source]
        set capture [get_node_info -name $destination]
        set mismatches {}
        foreach {role expected actual} [list launch $expected_from $launch capture $expected_to $capture] {
            if {$expected eq ""} {continue}
            set expected_name [get_node_info -name $expected]
            if {$actual ne $expected_name} {lappend mismatches "expected $role $expected_name"}
        }
        if {[llength $mismatches]} {
            primitive_write $file [list $label $kind $check endpoint-mismatch $launch $capture {} {} {} {} \
                [join $mismatches {, }]]
            return 0
        }
        set slack {}
        set pins {}
        set clock_pin {}
        if {$status eq "timed"} {
            set slack [get_path_info -slack $path]
            if {![string is double -strict $slack]} {error "A timed path has no numeric slack"}
            if {$kind ne "internal"} {
                lassign [primitive_physical_points $path $macro $site $kind] clock_seen pins
                if {$clock_seen} {set clock_pin [expr {$kind eq "ingress" ? {clk[0]} : {clk[1]}}]}
                if {$pins eq "" || !$clock_seen} {set status missing-physical-witness}
            }
            if {$status eq "timed" && $slack < 0} {set status negative-slack}
        }
        set report {}
        if {$detail} {
            set report "$label-$kind-$check.rpt"
            if {$status eq "false-path"} {lappend flags -false_path}
            report_timing {*}$flags -file [file join $output $report]
        }
        primitive_write $file [list $label $kind $check $status $launch $capture $slack [join $pins ,] $clock_pin $report {}]
        return [expr {$status eq "timed"}]
    }
}

proc primitive_run {cases output} {
    set codec [get_clocks -nowarn clk_125m]
    if {[get_collection_size $codec] != 1} {error "Expected one codec clock"}
    foreach_in_collection clock $codec {
        if {[get_clock_info -period $clock] != 8.0} {error "Expected 125 MHz codec clock"}
    }
    set found 0
    foreach_in_collection corner [get_available_operating_conditions] {
        if {[get_operating_conditions_info -display_name $corner] eq "Slow 900mV 100C Model"} {
            set_operating_conditions $corner
            update_timing_netlist
            set found 1
            break
        }
    }
    if {!$found} {error "Missing the slow 100 C corner"}
    set detail [expr {[dict size $cases] <= 4}]
    set paths [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
    set cells [open [file join $output cells.tsv] {WRONLY CREAT EXCL}]
    set edges [open [file join $output edges.tsv] {WRONLY CREAT EXCL}]
    set unresolved 0
    try {
        primitive_write $paths {case boundary check status launch capture slack_ns data_pins clock_pin report diagnostic}
        primitive_write $cells {case macro site wysiwyg_type exact_reg0 exact_reg1 local_nodes data_walk_enabled data_walk_including_disabled status}
        primitive_write $edges {case edge_id source destination edge_type delay_type disabled min_rr_ns max_rr_ns}
        dict for {label row} $cases {
            lassign $row macro expected_site
            if {[catch {primitive_bind $macro $expected_site} objects]} {
                primitive_write $cells [list $label $macro $expected_site {} {} {} {} {} {} $objects]
                incr unresolved
                continue
            }
            lassign $objects reg0 reg1 cell site buried local
            set graph_status bound
            if {[catch {primitive_edges $edges $label $reg0 $reg1 $buried $local} graph]} {
                set enabled {}
                set including_disabled {}
                set graph_status "graph query unavailable: $graph"
                incr unresolved
            } else {
                lassign $graph enabled including_disabled
            }
            primitive_write $cells [list $label $macro $site [get_cell_info -wysiwyg_type $cell] [get_node_info -name $reg0] \
                [get_node_info -name $reg1] [dict size $local] $enabled $including_disabled $graph_status]
            foreach kind {ingress internal egress} {
                foreach check {setup hold} {
                    if {[catch {primitive_query $paths $output $detail $label $macro $site $codec $reg0 $reg1 $kind $check} result]} {
                        primitive_write $paths [list $label $kind $check query-error {} {} {} {} {} {} $result]
                        incr unresolved
                    } elseif {!$result} {
                        incr unresolved
                    }
                }
            }
        }
    } finally {
        close $edges
        close $cells
        close $paths
    }
    if {$unresolved} {error "$unresolved unresolved DSP primitive checks at slow100. See cells.tsv, edges.tsv and paths.tsv."}
    puts "P1_DSP_PRIMITIVE_FOCUS_COMPLETE macros=[dict size $cases] corner=slow100"
}

if {[llength $quartus(args)] != 3} {error "Usage: quartus_sta -t probe_p1_dsp_primitive_arcs.tcl project case-table report-directory"}
lassign $quartus(args) project case_table output
set cases [primitive_cases $case_table]
set output [file normalize $output]
file mkdir $output
project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    primitive_run $cases $output
} finally {project_close}
