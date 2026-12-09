package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 2} {
    error "Usage: quartus_sta -t audit_p1_coeff_timing.tcl project report_directory"
}
lassign $quartus(args) project output
set output [file normalize $output]
file mkdir $output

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
        set prefix "codec_region|codec|stage|source|stripe_encoder|packet|frame_encoder|tiles?${tile}?.engine|tile"
        set context_ram [get_registers -nowarn [list $prefix|luma|engine|entropy|context_memory?*?.magnitudes* \
                                                        $prefix|chroma*|*|entropy|context_memory?*?.magnitudes*]]
        set tokens [get_registers -nowarn $prefix|writer|coefficient_token*]
        set seeds [get_registers -nowarn $prefix|writer|coefficients|small_seed*]
        foreach group [list [list stencil-to-token $context_ram $tokens] [list token-to-seed $tokens $seeds]] {
            lassign $group label launch capture
            set from_count [get_collection_size $launch]
            set to_count [get_collection_size $capture]
            if {$from_count == 0 || $to_count == 0} {error "Missing $label endpoints in tile $tile"}
            lappend groups [list $tile-$label $launch $capture $from_count $to_count]
        }
        set direct [get_timing_paths -setup -from_clock $codec -to_clock $codec -from $context_ram -to $seeds -npaths 1]
        if {[get_collection_size $direct] != 0} {error "An unsplit context-RAM-to-seed path survived in tile $tile"}
    }

    set table [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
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
                        puts $table [join [list $label $corner_name $check $from_count $to_count \
                            [get_path_info -slack $path] [get_path_info -data_delay $path] \
                            [get_path_info -num_logic_levels $path] $start $end $report] \t]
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
} finally {
    project_close
}
