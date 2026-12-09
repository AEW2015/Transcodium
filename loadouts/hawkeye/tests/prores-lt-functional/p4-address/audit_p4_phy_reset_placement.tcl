package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] ni {2 3}} {
    error "Usage: quartus_sta -t audit_p4_phy_reset_placement.tcl project report_directory ?local-native?"
}
lassign $quartus(args) project output reset_profile
if {$reset_profile ni {{} local-native}} {error "Unknown Bank A reset profile"}
set output [file normalize $output]
file mkdir $output

proc phy_path_sites {path source capture} {
    set file [open $path r]
    set source_sites {}
    set capture_sites {}
    try {
        while {[gets $file line] >= 0} {
            set fields [split $line {;}]
            if {[llength $fields] != 10} {continue}
            set node [string trim [lindex $fields 8]]
            set site [string trim [lindex $fields 6]]
            if {$node eq "$source|q" && [regexp {^FF_X[0-9]+_Y[0-9]+_N[0-9]+$} $site]} {
                lappend source_sites $site
            }
            if {$node eq $capture && [regexp {^TILECTRL_X[0-9]+_Y[0-9]+_N[0-9]+$} $site]} {
                lappend capture_sites $site
            }
        }
    } finally {
        close $file
    }
    set source_sites [lsort -unique $source_sites]
    set capture_sites [lsort -unique $capture_sites]
    if {[llength $source_sites] != 1 || [llength $capture_sites] != 1} {
        error "Did not find unique physical register sites in $path"
    }
    return [list [lindex $source_sites 0] [lindex $capture_sites 0]]
}

set source_name {ddr|bank_a_emif|bank_b_emif|arch|arch_inst|non_hps.core_clks_rsts_inst|reset_sync_pri_sdc_anchor}
set capture_name {ddr|bank_a_emif|bank_b_emif|arch|arch_inst|io_tiles_wrap_inst|io_tiles_inst|tile_gen[0].tile_ctrl_inst~hmc_reg1}
set expected_source_site FF_X31_Y45_N56
set expected_capture_site TILECTRL_X78_Y114_N2
set local_name {ddr|a_native_reset_n}

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set source [get_keepers -nowarn $source_name]
    set capture [get_keepers -nowarn [string map {{[} ? {]} ?} $capture_name]]
    set launch_clock [get_clocks -nowarn {ddr|bank_a_emif|bank_b_emif_core_usr_clk}]
    set capture_clock [get_clocks -nowarn {ddr|bank_a_emif|bank_b_emif_phy_clk_l_0}]
    foreach collection [list $source $capture $launch_clock $capture_clock] {
        if {[get_collection_size $collection] != 1} {error "Expected exact Bank A PHY reset anchors and clocks"}
    }
    if {$reset_profile eq "local-native"} {
        set native [get_keepers -nowarn $local_name]
        if {[get_collection_size $native] != 1} {error "Expected exact local Bank A reset register"}
        set checks [list \
            [list reset-release $source $native $launch_clock $source_name $local_name {recovery removal}] \
            [list local-to-phy $native $capture $capture_clock $local_name $capture_name {setup hold}]]
    } else {
        set checks [list \
            [list phy-reset $source $capture $capture_clock $source_name $capture_name {setup hold}]]
    }
    set table [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
    set pass 1
    try {
        puts $table "corner\tcheck\tslack_ns\tlaunch\tcapture\tlaunch_site\tcapture_site\tbinding_pass\treport"
        set corners {}
        foreach_in_collection condition [get_available_operating_conditions] {
            set corner [get_operating_conditions_info -display_name $condition]
            set_operating_conditions $condition
            update_timing_netlist
            foreach group $checks {
                lassign $group label launch latch latch_clock launch_name latch_name kinds
                foreach check $kinds {
                    set flags [list -$check -from_clock $launch_clock -to_clock $latch_clock \
                        -from $launch -to $latch -npaths 1]
                    set paths [get_timing_paths {*}$flags]
                    if {[get_collection_size $paths] != 1} {error "Missing Bank A $label $check path at $corner"}
                    set report "$label-[llength $corners]-$check.rpt"
                    set path [file join $output $report]
                    report_timing {*}$flags -detail full_path -file $path
                    set source_site {}
                    set capture_site {}
                    set binding_pass 1
                    if {$label ne "reset-release"} {
                        lassign [phy_path_sites $path $launch_name $latch_name] source_site capture_site
                        set binding_pass [expr {$capture_site eq $expected_capture_site &&
                            ($reset_profile eq "local-native" || $source_site eq $expected_source_site)}]
                    }
                    foreach_in_collection arc $paths {
                        set from [get_node_info -name [get_path_info -from $arc]]
                        set to [get_node_info -name [get_path_info -to $arc]]
                        if {$from ne $launch_name || $to ne $latch_name} {error "Wrong Bank A $label path"}
                        set slack [get_path_info -slack $arc]
                        if {!$binding_pass || $slack < 0} {set pass 0}
                        puts $table [join [list $corner $check $slack $from $to $source_site $capture_site $binding_pass $report] \t]
                    }
                }
            }
            lappend corners $corner
        }
        set expected {{Slow 900mV 100C Model} {Slow 900mV 0C Model} {Fast 900mV 100C Model} {Fast 900mV 0C Model}}
        if {[lsort $corners] ne [lsort $expected]} {error "Incomplete four-corner PHY reset audit"}
    } finally {
        close $table
    }
    puts "P4_PHY_RESET_AUDIT_COMPLETE corners=[llength $corners] passed=$pass"
    if {!$pass} {error "Bank A PHY reset timing or donor site binding failed"}
} finally {
    project_close
}
