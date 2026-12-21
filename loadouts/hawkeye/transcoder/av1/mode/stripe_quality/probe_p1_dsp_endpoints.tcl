package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 3} {
    error "Usage: quartus_sta -t probe_p1_dsp_endpoints.tcl project focus.tsv report_directory"
}
lassign $quartus(args) project focus output
set output [file normalize $output]
file mkdir $output

proc dsp_focus_glob {name} {
    return [string map {{[} ? {]} ?} $name]
}

proc dsp_focus_read {path} {
    set selections {}
    set file [open $path r]
    try {
        set expected {case macro site ingress_launch ingress_capture ingress_pin egress_launch egress_capture egress_pin packed_operands packed_sums}
        if {[gets $file] ne [join $expected \t]} {error "Expected the authenticated focused DSP witness table"}
        while {[gets $file line] >= 0} {
            set fields [split $line \t]
            lassign $fields label macro site launch operand input_pin sum result output_pin operands sums
            if {[llength $fields] != 11 || ![regexp {^(forward|inverse)-tile([01])-(luma|chroma)-(0|[1-9][0-9]*)$} $label -> direction tile plane lane] ||
                ![regexp {^MPDSP_X[0-9]+_Y[0-9]+_N[0-9]+$} $site] || [dict exists $selections $label]} {
                error "Malformed or duplicate DSP witness row: $label"
            }
            set transform [expr {$direction eq "forward" ? "encode_transform|transform" : "inverse_transform"}]
            set prefix [format {codec_region|codec|stage|source|stripe_encoder|packet|frame_encoder|tiles[%d].engine|tile|%s|engine|scanned|reconstruction|transform|%s|core|%s.butterfly|} $tile $plane $transform $direction]
            set conductor [format {%sbutterflies[%d].coefficients} $prefix $lane]
            set sum_stem [format {%sbutterflies[%d].result_sum} $prefix $lane]
            set operands [split $operands ,]
            set sums [split $sums ,]
            foreach item [concat [list $macro $launch $operand $input_pin] $operands $sums] {
                if {[string first $prefix $item] != 0 || [regexp {[*?]} $item]} {error "DSP witness escaped $label: $item"}
            }
            if {![regexp {^add_[0-9]+~DATAOUTA0$} [string range $macro [string length $prefix] end]] ||
                ![regexp {^\|(ax|ay|az|bx|by|bz)\[[0-9]+\]$} [string range $input_pin [string length $macro] end]] ||
                [string first $macro $input_pin] != 0 || $operand ni $operands} {
                error "DSP ingress does not bind an exact packed operand and macro in $label"
            }
            foreach name $sums {
                if {[string first $sum_stem $name] != 0 ||
                    ![regexp {^\[(1[1-9]|2[0-9]|3[0-2])\]$} [string range $name [string length $sum_stem] end]]} {
                    error "Packed sum escaped the fitted lane in $label: $name"
                }
            }
            if {$sum ne "" || $result ne "" || $output_pin ne ""} {
                if {$sum ni $sums || [string first $conductor $result] != 0 || [regexp {[*?]} $result] ||
                    [string first $macro $output_pin] != 0 ||
                    ![regexp {^\|(resulta|resultb)\[[0-9]+\]$} [string range $output_pin [string length $macro] end]]} {
                    error "DSP egress escaped the recorded packed lane in $label"
                }
            }
            if {$sum eq ""} {
                # This inverse witness has no archived egress. Nominate the
                # matching physical result bit directly from its Fitter row.
                set sum [string map {.operand_b .result_sum} $operand]
                if {$sum ni $sums} {error "No exact Fitter result bit for inverse witness $label"}
            }
            dict set selections $label [list $macro $site $launch $operand $input_pin $sum $result $output_pin $operands $sums]
        }
    } finally {
        close $file
    }
    if {[dict size $selections] == 0 || [dict size $selections] > 4} {error "Expected one to four focused packed-DSP lanes"}
    return $selections
}

proc dsp_focus_names {registers} {
    set names {}
    foreach_in_collection node $registers {lappend names [get_node_info -name $node]}
    return $names
}

proc dsp_focus_exact {expected} {
    set registers [get_registers -nowarn [lmap name $expected {dsp_focus_glob $name}]]
    set keep [dict create]
    set discard {}
    foreach_in_collection node $registers {
        set name [get_node_info -name $node]
        if {$name in $expected} {
            if {[dict exists $keep $name]} {error "Ambiguous exact TimeQuest register: $name"}
            dict set keep $name $node
        } else {
            lappend discard $name
        }
    }
    # Pass selected node objects directly to get_timing_paths. Looking up
    # their names again can reintroduce duplicated registers.
    return [list $keep $discard]
}

proc dsp_focus_path {table output label check category restrictions expected_from expected_to} {
    set flags [list -$check {*}$restrictions -npaths 1]
    set paths [get_timing_paths {*}$flags]
    if {[get_collection_size $paths] == 0} {
        puts $table [join [list $label $check $category missing-path {} {} {} {} {}] \t]
        return 0
    }
    if {[get_collection_size $paths] != 1} {error "Expected one routed path for $label"}
    foreach_in_collection path $paths {
        set from [get_node_info -name [get_path_info -from $path]]
        set to [get_node_info -name [get_path_info -to $path]]
        if {($expected_from ne "" && $from ni $expected_from) || ($expected_to ne "" && $to ni $expected_to)} {
            error "Routed endpoint outside its exact $label collection: $from -> $to"
        }
        set slack [get_path_info -slack $path]
        set report "$label-$check.rpt"
        puts $table [join [list $label $check $category observed $from $to $slack \
            [get_path_info -data_delay $path] $report] \t]
        report_timing {*}$flags -detail full_path -file [file join $output $report]
        return 1
    }
}

set selections [dsp_focus_read $focus]
project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set codec [get_clocks -nowarn clk_125m]
    if {[get_collection_size $codec] != 1} {error "Expected one codec clock"}
    foreach_in_collection clock $codec {
        if {[get_clock_info -period $clock] != 8.0} {error "Expected the 125 MHz codec clock"}
    }
    set found 0
    foreach_in_collection condition [get_available_operating_conditions] {
        if {[get_operating_conditions_info -display_name $condition] eq "Slow 900mV 100C Model"} {
            set_operating_conditions $condition
            update_timing_netlist
            set found 1
            break
        }
    }
    if {!$found} {error "Missing the archived slow 100 C timing corner"}

    set nodes [open [file join $output nodes.tsv] {WRONLY CREAT EXCL}]
    set arcs [open [file join $output arcs.tsv] {WRONLY CREAT EXCL}]
    set failures 0
    set clock_flags [list -from_clock $codec -to_clock $codec]
    try {
        puts $nodes "case\trole\trequested\tbound"
        puts $arcs "query\tcheck\tcategory\tstatus\tlaunch\tcapture\tslack_ns\tdata_delay_ns\treport"
        dict for {label row} $selections {
            lassign $row macro site launch operand input_pin sum result output_pin expected_inputs expected_sums
            set macro_nodes [dict create]
            foreach_in_collection node [get_registers -nowarn "[dsp_focus_glob $macro]*"] {
                set name [get_node_info -name $node]
                if {$name eq $macro || [string first "${macro}|" $name] == 0 ||
                    [string first "${macro}~" $name] == 0 || [string first "${macro}." $name] == 0} {
                    dict set macro_nodes $name $node
                }
            }
            puts $nodes [join [list $label macro-register-inventory $macro [join [dict keys $macro_nodes] ,]] \t]
            puts $nodes [join [list $label archived-macro-site $macro $site] \t]
            foreach pin [list $input_pin $output_pin] {
                if {$pin eq ""} {continue}
                set pin_match unknown-command
                if {[llength [info commands get_pins]]} {
                    if {[catch {set pin_names [dsp_focus_names [get_pins -nowarn [dsp_focus_glob $pin]]]}]} {
                        set pin_match lookup-unavailable
                    } else {
                        set pin_match [expr {$pin in $pin_names ? $pin : ""}]
                    }
                }
                puts $nodes [join [list $label archived-physical-pin $pin $pin_match] \t]
            }
            lassign [dsp_focus_exact $expected_inputs] inputs discarded_inputs
            lassign [dsp_focus_exact $expected_sums] sums
            lassign [dsp_focus_exact [list $launch]] launches
            foreach {role expected actual} [list packed-operands $expected_inputs [dict keys $inputs] \
                                               packed-sums $expected_sums [dict keys $sums] \
                                               archived-launch $launch [dict keys $launches]] {
                puts $nodes [join [list $label $role [join $expected ,] [join $actual ,]] \t]
            }
            if {$discarded_inputs ne ""} {
                puts $nodes [join [list $label discarded-operand-neighbors [join $discarded_inputs ,] {}] \t]
            }
            if {![dict exists $launches $launch] || ![dict exists $inputs $operand] || ![dict exists $sums $sum]} {
                incr failures
                puts $arcs [join [list $label setup mandatory missing-exact-witness-register {} {} {} {} {}] \t]
                continue
            }
            set launch_reg [dict get $launches $launch]
            set operand_reg [dict get $inputs $operand]
            set sum_reg [dict get $sums $sum]
            if {![dsp_focus_path $arcs $output $label-ingress setup control \
                    [list {*}$clock_flags -from $launch_reg -to $operand_reg] [list $launch] [list $operand]]} {incr failures}

            if {$result ne ""} {
                lassign [dsp_focus_exact [list $result]] state
                if {![dict exists $state $result]} {
                    incr failures
                    puts $arcs [join [list $label-egress hold control missing-exact-witness-register {} {} {} {} {}] \t]
                } elseif {![dsp_focus_path $arcs $output $label-egress hold control \
                        [list {*}$clock_flags -from $sum_reg -to [dict get $state $result]] [list $sum] [list $result]]} {incr failures}
            } else {
                dsp_focus_path $arcs $output $label-unrestricted-from-sum hold diagnostic \
                    [list -from $sum_reg] [list $sum] {}
            }

            foreach check {setup hold} {
                if {![dsp_focus_path $arcs $output $label-logical-internal $check mandatory \
                        [list {*}$clock_flags -from $operand_reg -to $sum_reg] [list $operand] [list $sum]]} {incr failures}
                dsp_focus_path $arcs $output $label-unrestricted-to-sum $check diagnostic \
                    [list -to $sum_reg] {} [list $sum]
            }
            if {[dict size $macro_nodes] != 0} {
                set node_name [lindex [lsort [dict keys $macro_nodes]] 0]
                dsp_focus_path $arcs $output $label-unrestricted-to-macro setup diagnostic \
                    [list -to [dict get $macro_nodes $node_name]] {} [list $node_name]
            }
        }
    } finally {
        close $arcs
        close $nodes
    }
    if {$failures} {error "$failures focused mandatory paths or archived controls are unresolved. See arcs.tsv and nodes.tsv."}
    puts "P1_DSP_ENDPOINT_FOCUS_COMPLETE lanes=[dict size $selections] corner=slow100"
} finally {
    project_close
}
