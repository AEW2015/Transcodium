package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 2} {
    error "Usage: quartus_sta -t audit_run_prefix.tcl project output_directory"
}
lassign $quartus(args) project output
set output [file normalize $output]
file mkdir $output

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set clock [get_clocks -nowarn clk_125m]
    if {[get_collection_size $clock] != 1} {error "Expected one codec clock"}
    foreach_in_collection item $clock {
        if {[get_clock_info -period $item] != 8.0} {error "Unexpected codec clock period"}
    }
    set groups [list]
    foreach worker {0 1} {
        set entropy "codec_region|codec|stage|source|source|packet|decoder|decode|parallel.workers?${worker}?.worker|plane|entropy"
        set launch [get_registers -nowarn $entropy|reservoir*]
        set capture [get_registers -nowarn $entropy|run_table*]
        set from_count [get_collection_size $launch]
        set to_count [get_collection_size $capture]
        if {$from_count == 0 || $to_count == 0} {error "RUN path did not bind in worker $worker"}
        lappend groups [list $worker $launch $capture $from_count $to_count]
    }
    set table [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
    try {
        puts $table "worker\tcorner\tcheck\tlaunch_count\tcapture_count\tslack_ns\tdata_delay_ns\tlogic_levels\tlaunch\tcapture\treport"
        set corner_index 0
        foreach_in_collection corner [get_available_operating_conditions] {
            set_operating_conditions $corner
            update_timing_netlist
            set name [get_operating_conditions_info -display_name $corner]
            foreach group $groups {
                lassign $group worker launch capture from_count to_count
                foreach check {setup hold} {
                    set flags [list -$check -from_clock $clock -to_clock $clock -from $launch -to $capture -npaths 1]
                    set paths [get_timing_paths {*}$flags]
                    if {[get_collection_size $paths] != 1} {error "Missing worker $worker $check path at $name"}
                    set report "worker-$worker-$corner_index-$check.rpt"
                    foreach_in_collection path $paths {
                        set from [get_node_info -name [get_path_info -from $path]]
                        set to [get_node_info -name [get_path_info -to $path]]
                        puts $table [join [list $worker $name $check $from_count $to_count [get_path_info -slack $path] \
                            [get_path_info -data_delay $path] [get_path_info -num_logic_levels $path] $from $to $report] "\t"]
                    }
                    report_timing {*}$flags -detail full_path -file [file join $output $report]
                }
            }
            incr corner_index
        }
        if {$corner_index != 4} {error "Expected all four timing corners"}
    } finally {
        close $table
    }
} finally {
    project_close
}
