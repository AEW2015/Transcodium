package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 2} {
    error "Usage: quartus_sta -t audit_placement.tcl project output_directory"
}
lassign $quartus(args) project output
set output [file normalize $output]
file mkdir $output

set paths {
    {bank-a-phy-reset
        {ddr|bank_a_emif|bank_b_emif|*|reset_sync_pri_sdc_anchor}
        {ddr|bank_a_emif|bank_b_emif|*|tile_gen?0?.tile_ctrl_inst~hmc_reg1}}
    {pcie-hip-rx-102
        {pcie|endpoint|native_hip|*|wys~pld_clk.reg}
        {pcie|application|rx_sample?102?}}
}

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set table [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
    try {
        puts $table "path\tcorner\tcheck\tslack_ns\tlaunch\tcapture\treport"
        set corner_index 0
        foreach_in_collection corner [get_available_operating_conditions] {
            set_operating_conditions $corner
            update_timing_netlist
            set name [get_operating_conditions_info -display_name $corner]
            foreach path $paths {
                lassign $path label source_pattern target_pattern
                set sources [get_keepers -nowarn $source_pattern]
                set targets [get_keepers -nowarn $target_pattern]
                if {[get_collection_size $sources] == 0 || [get_collection_size $targets] == 0} {
                    error "$label launch or capture did not bind"
                }
                foreach check {setup hold} {
                    set flags [list -$check -from $sources -to $targets -npaths 1]
                    set worst [get_timing_paths {*}$flags]
                    if {[get_collection_size $worst] != 1} {error "$label missing $check path at $name"}
                    set report "$label-$corner_index-$check.rpt"
                    foreach_in_collection arc $worst {
                        set launch [get_node_info -name [get_path_info -from $arc]]
                        set capture [get_node_info -name [get_path_info -to $arc]]
                        puts $table [join [list $label $name $check [get_path_info -slack $arc] \
                            $launch $capture $report] "\t"]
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
