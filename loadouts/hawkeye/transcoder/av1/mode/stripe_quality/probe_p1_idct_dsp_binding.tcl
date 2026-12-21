package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] ni {3 4}} {
    error "Usage: quartus_sta -t probe_p1_idct_dsp_binding.tcl project macro-candidates.tsv report_directory ?scope:lane,...?"
}
lassign $quartus(args) project inventory output focus
set output [file normalize $output]
file mkdir $output

proc idct_probe_glob {name} {
    return [string map {{[} ? {]} ?} $name]
}

proc idct_probe_prefix {scope direction} {
    lassign [split $scope -] tile plane
    set transform [expr {$direction eq "forward" ? "encode_transform|transform" : "inverse_transform"}]
    return [format {codec_region|codec|stage|source|stripe_encoder|packet|frame_encoder|tiles[%d].engine|tile|%s|engine|scanned|reconstruction|transform|%s|core|%s.butterfly} [string index $tile end] $plane $transform $direction]
}

proc idct_probe_read {path} {
    set scopes {}
    set macros {}
    set direction {}
    set file [open $path r]
    try {
        if {[gets $file] ne "scope\tlane\tmacro\tlogical_output_register"} {
            error "Expected the authenticated Fitter macro inventory"
        }
        while {[gets $file line] >= 0} {
            set fields [split $line \t]
            lassign $fields scope lane macro packed
            if {[llength $fields] != 4 || ![regexp {^tile[01]-(luma|chroma)$} $scope] ||
                ![regexp {^(0|[1-9][0-9]*)$} $lane] ||
                ![regexp {\|core\|(inverse|forward)\.butterfly\|add_[0-9]+~DATAOUTA0$} $macro -> transform]} {
                error "Invalid transform DSP inventory row: $line"
            }
            if {$direction ne "" && $direction ne $transform} {error "Expected one transform per DSP inventory"}
            set direction $transform
            set prefix [idct_probe_prefix $scope $direction]
            set stem [format {%s|butterflies[%d].result_sum} $prefix $lane]
            set upper [expr {$direction eq "forward" && [string match *chroma $scope] ? 32 : 31}]
            if {$packed ne [format {%s[11..%d]} $stem $upper] ||
                [string first "$prefix|" $macro] != 0 ||
                ![regexp {^add_[0-9]+~DATAOUTA0$} [string range $macro [expr {[string length $prefix] + 1}] end]] ||
                [dict exists $scopes $scope $lane] || [dict exists $macros $macro]} {
                error "The exact packed lane mapping does not bind $scope lane $lane"
            }
            dict set scopes $scope $lane [list $macro $stem $upper]
            dict set macros $macro 1
        }
    } finally {
        close $file
    }
    foreach scope {tile0-luma tile0-chroma tile1-luma tile1-chroma} {
        set count [expr {[string match *luma $scope] ? 32 : 16}]
        set expected {}
        for {set lane 0} {$lane < $count} {incr lane} {lappend expected $lane}
        if {![dict exists $scopes $scope] ||
            [lsort -integer [dict keys [dict get $scopes $scope]]] ne $expected} {
            error "Incomplete packed $direction DCT inventory for $scope"
        }
    }
    return [list $direction $scopes]
}

proc idct_probe_path {clock from to} {
    set paths [get_timing_paths -setup -from_clock $clock -to_clock $clock -from $from -to $to -npaths 1]
    if {[get_collection_size $paths] != 1} {return [list {} {} {}]}
    foreach_in_collection path $paths {
        return [list [get_node_info -name [get_path_info -from $path]] \
            [get_node_info -name [get_path_info -to $path]] [get_path_info -slack $path]]
    }
}

lassign [idct_probe_read $inventory] direction scopes
if {$focus ne ""} {
    set selected_lanes {}
    foreach selection [split $focus ,] {
        if {![regexp {^(tile[01]-(luma|chroma)):(0|[1-9][0-9]*)$} $selection -> scope plane lane] ||
            ![dict exists $scopes $scope $lane] || [dict exists $selected_lanes $scope $lane]} {
            error "Expected one unique inventory lane per focused selection: $selection"
        }
        dict set selected_lanes $scope $lane [dict get $scopes $scope $lane]
    }
    set scopes $selected_lanes
}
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

    # Reproduce the slow setup context where logical select-to-sum did not bind.
    set corner_found 0
    foreach_in_collection condition [get_available_operating_conditions] {
        if {[get_operating_conditions_info -display_name $condition] eq "Slow 900mV 100C Model"} {
            set_operating_conditions $condition
            update_timing_netlist
            set corner_found 1
            break
        }
    }
    if {!$corner_found} {error "Missing the slow 100 C diagnostic corner"}

    set names [open [file join $output registers.tsv] {WRONLY CREAT EXCL}]
    set arcs [open [file join $output arcs.tsv] {WRONLY CREAT EXCL}]
    set aliases [open [file join $output resolved-sum-aliases.tsv] {WRONLY CREAT EXCL}]
    set neighbors ""
    if {$focus ne ""} {
        set neighbors [open [file join $output incoming-neighbors.tsv] {WRONLY CREAT EXCL}]
        puts $neighbors "scope\tlane\tcandidate_register\tobserved_launch\tsetup_slack_ns"
    }
    set incomplete 0
    set tested_lanes 0
    try {
        puts $names "scope\trouted_register"
        puts $arcs "scope\tlane\tmacro\tcandidate_register\tstatus\tincoming_launch\tincoming_slack_ns\toutgoing_capture\toutgoing_slack_ns"
        puts $aliases "scope\trole\tnode"
        dict for {scope lanes} $scopes {
            set prefix [idct_probe_prefix $scope $direction]
            set glob [idct_probe_glob $prefix]
            set selected [get_registers -nowarn [list $glob|butterflies?*?.operand_a* $glob|butterflies?*?.operand_b* \
                $glob|butterflies?*?.operand_weight_a* $glob|butterflies?*?.operand_weight_b*]]
            set state [get_registers -nowarn $glob|butterflies?*?.coefficients*]
            if {[get_collection_size $selected] == 0 || [get_collection_size $state] == 0} {
                error "Missing logical operand or coefficient registers in $scope"
            }
            set scoped_registers [get_registers -nowarn "$glob|*"]
            foreach_in_collection node $scoped_registers {
                set name [get_node_info -name $node]
                if {[string first "$prefix|" $name] == 0} {puts $names [join [list $scope $name] \t]}
            }
            dict for {lane mapping} $lanes {
                incr tested_lanes
                lassign $mapping macro stem upper
                set candidates [get_registers -nowarn [list "[idct_probe_glob $macro]*" "[idct_probe_glob $stem]*"]]
                set found 0
                foreach_in_collection node $candidates {
                    set name [get_node_info -name $node]
                    set macro_match [expr {$name eq $macro || [string first "${macro}|" $name] == 0 ||
                        [string first "${macro}~" $name] == 0 || [string first "${macro}." $name] == 0}]
                    set logical_match 0
                    if {[string first $stem $name] == 0 &&
                        [regexp {^\[(0|[1-9][0-9]*)\](~(DUPLICATE|_Duplicate)_?[0-9]*)?$} \
                            [string range $name [string length $stem] end] -> bit] && $bit >= 11 && $bit <= $upper} {
                        set logical_match 1
                    }
                    if {!$macro_match && !$logical_match} {continue}
                    lassign [idct_probe_path $codec $selected $node] source incoming in_slack
                    lassign [idct_probe_path $codec $node $state] outgoing target out_slack
                    # A scoped alternate launch can expose a packed input name.
                    # It does not satisfy the mandatory logical operand arc.
                    if {$neighbors ne "" && $incoming ne $name} {
                        lassign [idct_probe_path $codec $scoped_registers $node] alternate arrival alt_slack
                        if {$arrival eq $name && [string first "$prefix|" $alternate] == 0} {
                            puts $neighbors [join [list $scope $lane $name $alternate $alt_slack] \t]
                        }
                    }
                    set status missing-both
                    if {$incoming eq $name} {set status select-to-sum}
                    if {$outgoing eq $name} {set status sum-to-state}
                    if {$incoming eq $name && $outgoing eq $name} {
                        set status both-arcs
                        set found 1
                        if {$macro_match} {puts $aliases [join [list $scope sum $name] \t]}
                    }
                    puts $arcs [join [list $scope $lane $macro $name $status $source $in_slack $target $out_slack] \t]
                }
                if {!$found} {
                    incr incomplete
                    puts $arcs [join [list $scope $lane $macro {} unresolved {} {} {} {}] \t]
                }
            }
        }
    } finally {
        if {$neighbors ne ""} {close $neighbors}
        close $aliases
        close $arcs
        close $names
    }
    if {$incomplete} {error "$incomplete $direction DSP lanes lack both directed setup arcs in the diagnostic corner"}
    set tag [expr {$direction eq "forward" ? "FDCT" : "IDCT"}]
    if {$focus eq ""} {
        puts "P1_${tag}_DSP_BINDING_PROBE_COMPLETE scopes=4 lanes=96 corner=slow100"
    } else {
        puts "P1_${tag}_DSP_BINDING_FOCUS_COMPLETE scopes=[dict size $scopes] lanes=$tested_lanes corner=slow100"
    }
} finally {
    project_close
}
