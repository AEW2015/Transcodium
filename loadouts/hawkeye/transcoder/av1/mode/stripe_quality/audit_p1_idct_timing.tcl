package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] ni {2 3}} {
    error "Usage: quartus_sta -t audit_p1_idct_timing.tcl project report_directory ?fitted_dsp_aliases.tsv?"
}
lassign $quartus(args) project output alias_path
set output [file normalize $output]
file mkdir $output

proc idct_read_aliases {path} {
    set aliases {}
    set seen {}
    if {$path eq ""} {return $aliases}
    set file [open $path r]
    try {
        if {[gets $file] ne "scope\trole\tnode"} {error "Expected scope, role and node columns in the DSP alias TSV"}
        while {[gets $file line] >= 0} {
            set fields [split $line \t]
            lassign $fields scope role node
            if {[llength $fields] != 3 || ![regexp {^tile([01])-(luma|chroma)$} $scope -> tile plane] ||
                $role ni {operands sum} || $node eq "" || [regexp {[*?]} $node] || [dict exists $seen $node]} {
                error "Expected a unique exact inverse-DCT DSP register alias: $line"
            }
            set prefix [format {codec_region|codec|stage|source|stripe_encoder|packet|frame_encoder|tiles[%d].engine|tile|%s|engine|scanned|reconstruction|transform|inverse_transform|core|inverse.butterfly|} $tile $plane]
            if {[string first $prefix $node] != 0} {error "DSP alias escaped $scope: $node"}
            dict set seen $node $role
            dict lappend aliases "$scope-$role" $node
        }
    } finally {
        close $file
    }
    return $aliases
}

proc idct_registers {patterns aliases scope role} {
    set key "$scope-$role"
    if {![dict exists $aliases $key]} {return [get_registers -nowarn $patterns]}
    set exact [dict get $aliases $key]
    foreach name $exact {lappend patterns [string map {{[} ? {]} ?} $name]}
    set registers [get_registers -nowarn $patterns]
    set names {}
    foreach_in_collection node $registers {dict set names [get_node_info -name $node] 1}
    foreach name $exact {
        if {![dict exists $names $name]} {error "Missing exact fitted alias for $scope $role: $name"}
    }
    return $registers
}

set aliases [idct_read_aliases $alias_path]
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
    foreach tile {0 1} {
        set prefix "codec_region|codec|stage|source|stripe_encoder|packet|frame_encoder|tiles?${tile}?.engine|tile|luma|engine|scanned|reconstruction|transform|inverse_transform|core|inverse.butterfly"
        set lanes "$prefix|butterflies?*?."
        set issue [get_registers -nowarn [list $prefix|issue_stage* $prefix|issue_slot*]]
        set state [get_registers -nowarn ${lanes}coefficients*]
        set selected [idct_registers [list ${lanes}operand_a* ${lanes}operand_b* \
                                         ${lanes}operand_weight_a* ${lanes}operand_weight_b*] $aliases tile$tile-luma operands]
        set mac [idct_registers [list ${lanes}result_sum*] $aliases tile$tile-luma sum]
        set linear [get_registers -nowarn ${lanes}result_linear*]
        foreach group [list [list issue-to-select $issue $selected] [list state-to-select $state $selected] \
                            [list select-to-dsp-sum $selected $mac] [list dsp-sum-to-rounded-state $mac $state] \
                            [list linear-to-clipped-state $linear $state]] {
            lassign $group label launch capture
            set from_count [get_collection_size $launch]
            set to_count [get_collection_size $capture]
            if {$from_count == 0 || $to_count == 0} {error "Missing $label endpoints in luma tile $tile"}
            lappend groups [list $tile-$label $launch $capture $from_count $to_count]
        }
        set bypass [get_timing_paths -setup -from_clock $codec -to_clock $codec -from $issue -to $mac -npaths 1]
        if {[get_collection_size $bypass] != 0} {error "An unsplit issue-to-DSP path survived in luma tile $tile"}
    }

    set table [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
    set failed 0
    try {
        puts $table "group\tcorner\tcheck\tlaunch_count\tcapture_count\tslack_ns\tdata_delay_ns\tlogic_levels\tlaunch\tcapture\treport"
        set index 0
        foreach_in_collection corner [get_available_operating_conditions] {
            set_operating_conditions $corner
            update_timing_netlist
            set corner_name [get_operating_conditions_info -display_name $corner]
            foreach group $groups {
                lassign $group label launch capture from_count to_count
                foreach check {setup hold} {
                    set flags [list -$check -from_clock $codec -to_clock $codec -from $launch -to $capture -npaths 1]
                    set paths [get_timing_paths {*}$flags]
                    if {[get_collection_size $paths] != 1} {error "Missing $label $check path at $corner_name"}
                    set report "$label-$index-$check.rpt"
                    foreach_in_collection path $paths {
                        set start [get_node_info -name [get_path_info -from $path]]
                        set end [get_node_info -name [get_path_info -to $path]]
                        set slack [get_path_info -slack $path]
                        if {$slack < 0} {incr failed}
                        puts $table [join [list $label $corner_name $check $from_count $to_count $slack \
                            [get_path_info -data_delay $path] [get_path_info -num_logic_levels $path] \
                            $start $end $report] \t]
                    }
                    report_timing {*}$flags -detail full_path -file [file join $output $report]
                }
            }
            incr index
        }
        if {$index != 4} {error "Expected all four HawkEye timing corners"}
    } finally {
        close $table
    }
    if {$failed} {error "$failed inverse-DCT path/corner/check groups have negative slack"}
} finally {
    project_close
}
