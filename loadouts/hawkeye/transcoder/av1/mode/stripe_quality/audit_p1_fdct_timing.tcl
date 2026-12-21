package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] ni {2 3}} {
    error "Usage: quartus_sta -t audit_p1_fdct_timing.tcl project report_directory ?fitted_dsp_aliases.tsv?"
}
lassign $quartus(args) project output alias_path
set output [file normalize $output]
file mkdir $output

proc fdct_read_aliases {path} {
    set aliases {}
    set assigned {}
    if {$path eq ""} {return $aliases}
    set file [open $path r]
    try {
        if {[gets $file] ne "scope\trole\tnode"} {error "Expected scope, role and node columns in the DSP alias TSV"}
        while {[gets $file line] >= 0} {
            set fields [split $line \t]
            lassign $fields scope role node
            if {[llength $fields] != 3 || ![regexp {^tile[01]-(luma|chroma)$} $scope] ||
                $role ni {operands sum} || $node eq "" || [regexp {[*?]} $node]} {
                error "Expected an exact forward-DCT operand or sum alias: $line"
            }
            if {[dict exists $assigned $node]} {error "Duplicate DSP alias: $line"}
            dict set assigned $node $role
            dict set aliases $scope $role $node 1
        }
    } finally {
        close $file
    }
    return $aliases
}

proc fdct_bind {table scope prefix role stems aliases} {
    # Quartus globs indexed hierarchy and generated lane names. Check the
    # returned names against the literal scope and register class afterwards.
    set escaped_prefix [string map {{[} ? {]} ?} $prefix]
    set patterns {}
    foreach stem $stems {
        lappend patterns "$escaped_prefix|$stem*" "$escaped_prefix|butterflies?*?.$stem*"
    }
    foreach node $aliases {
        if {[string first "$prefix|" $node] != 0} {error "DSP alias escaped $scope: $node"}
        lappend patterns [string map {{[} ? {]} ?} $node]
    }
    set nodes [get_registers -nowarn $patterns]
    set names {}
    set stem_pattern [join $stems |]
    # The Fitter can duplicate an already synthesized duplicate register.
    set duplicate_suffix {~(DUPLICATE_?[0-9]*|_Duplicate_?[0-9]*(DUPLICATE_?[0-9]*)?)}
    set name_pattern [format {^(butterflies\[[0-9]+\]\.)?(%s)(\[[0-9]+\])*(%s)?$} $stem_pattern $duplicate_suffix]
    foreach_in_collection node $nodes {
        set name [get_node_info -name $node]
        set origin logical
        if {$name in $aliases} {
            set origin fitted-alias
        } elseif {[string first "$prefix|" $name] != 0 ||
                  ![regexp $name_pattern [string range $name [expr {[string length $prefix] + 1}] end]]} {
            error "Unexpected $scope $role register: $name"
        }
        dict set names $name 1
        puts $table [join [list $scope $role $origin $name] \t]
    }
    foreach node $aliases {
        if {![dict exists $names $node]} {error "Missing exact fitted alias for $scope $role: $node"}
    }
    if {[dict size $names] == 0} {error "Missing $scope $role register collection"}
    return [list $nodes $names]
}

proc fdct_path {table label clock from to corner index check output} {
    lassign $from launch launch_names
    lassign $to capture capture_names
    set flags [list -$check -from_clock $clock -to_clock $clock -from $launch -to $capture -npaths 1]
    set paths [get_timing_paths {*}$flags]
    set entry [list $label $corner $check [dict size $launch_names] [dict size $capture_names]]
    if {[get_collection_size $paths] != 1} {
        puts $table [join [concat $entry [list missing-path {} {} {} {} {} {}]] \t]
        return 1
    }
    set report "$label-$index-$check.rpt"
    set failed 0
    foreach_in_collection path $paths {
        set source [get_node_info -name [get_path_info -from $path]]
        set target [get_node_info -name [get_path_info -to $path]]
        if {![dict exists $launch_names $source] || ![dict exists $capture_names $target]} {
            error "Unexpected $label $check path at $corner: $source -> $target"
        }
        set slack [get_path_info -slack $path]
        set failed [expr {$slack < 0}]
        set status [expr {$failed ? "negative-slack" : "pass"}]
        puts $table [join [concat $entry [list $status $slack [get_path_info -data_delay $path] \
            [get_path_info -num_logic_levels $path] $source $target $report]] \t]
    }
    report_timing {*}$flags -detail full_path -file [file join $output $report]
    return $failed
}

set aliases [fdct_read_aliases $alias_path]
set roles {
    slot       {issue_slot}
    issue      {issue_slot issue_stage}
    state      {coefficients}
    vector     {selected_vector}
    stage      {selected_stage selected_cos13}
    operands   {operand_a operand_b operand_weight_a operand_weight_b}
    linear     {result_linear}
    sum        {result_sum}
}
set boundaries {
    slot-to-vector       slot     vector
    state-to-vector      state    vector
    vector-to-operands   vector   operands
    stage-to-operands    stage    operands
    operands-to-dsp-sum  operands sum
    operands-to-linear   operands linear
    dsp-sum-to-state     sum      state
    linear-to-state      linear   state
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

    set groups {}
    set bypasses {}
    set table [open [file join $output nodes.tsv] {WRONLY CREAT EXCL}]
    try {
        puts $table "scope\trole\tmatch\trouted_node"
        foreach tile {0 1} {
            foreach plane {luma chroma} {
                set scope tile$tile-$plane
                set prefix [format {codec_region|codec|stage|source|stripe_encoder|packet|frame_encoder|tiles[%d].engine|tile|%s|engine|scanned|reconstruction|transform|encode_transform|transform|core|forward.butterfly} $tile $plane]
                foreach {role stems} $roles {
                    set names {}
                    if {[dict exists $aliases $scope $role]} {set names [dict keys [dict get $aliases $scope $role]]}
                    dict set bindings $role [fdct_bind $table $scope $prefix $role $stems $names]
                }
                foreach {arc from to} $boundaries {
                    lappend groups [list $scope-$arc [dict get $bindings $from] [dict get $bindings $to]]
                }
                foreach to {sum state} {
                    lappend bypasses [list $scope-issue-to-$to [dict get $bindings issue] [dict get $bindings $to]]
                }
            }
        }
    } finally {
        close $table
    }

    set table [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
    set failed 0
    set corners {}
    try {
        puts $table "group\tcorner\tcheck\tlaunch_count\tcapture_count\tstatus\tslack_ns\tdata_delay_ns\tlogic_levels\tlaunch\tcapture\treport"
        foreach_in_collection condition [get_available_operating_conditions] {
            set_operating_conditions $condition
            update_timing_netlist
            set corner [get_operating_conditions_info -display_name $condition]
            set index [llength $corners]
            foreach group $groups {
                lassign $group label from to
                foreach check {setup hold} {
                    incr failed [fdct_path $table $label $codec $from $to $corner $index $check $output]
                }
            }
            foreach bypass $bypasses {
                lassign $bypass label from to
                set paths [get_timing_paths -setup -from_clock $codec -to_clock $codec \
                    -from [lindex $from 0] -to [lindex $to 0] -npaths 1]
                foreach_in_collection path $paths {
                    incr failed
                    set source [get_node_info -name [get_path_info -from $path]]
                    set target [get_node_info -name [get_path_info -to $path]]
                    puts $table [join [list $label $corner setup [dict size [lindex $from 1]] \
                        [dict size [lindex $to 1]] stage-bypass [get_path_info -slack $path] \
                        [get_path_info -data_delay $path] [get_path_info -num_logic_levels $path] $source $target {}] \t]
                }
            }
            lappend corners $corner
        }
        set expected {{Fast 900mV 0C Model} {Fast 900mV 100C Model} {Slow 900mV 0C Model} {Slow 900mV 100C Model}}
        if {[lsort $corners] ne [lsort $expected]} {error "Expected the four HawkEye timing corners, found: $corners"}
    } finally {
        close $table
    }
    if {$failed} {error "$failed forward-DCT checks failed. See paths.tsv and nodes.tsv."}
    puts "P1_FDCT_TIMING_AUDIT_COMPLETE scopes=4 groups=[llength $groups] corners=[llength $corners]"
} finally {
    project_close
}
