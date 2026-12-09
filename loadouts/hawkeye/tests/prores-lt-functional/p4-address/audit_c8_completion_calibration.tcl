package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 2} {
    error "Usage: quartus_sta -t audit_c8_completion_calibration.tcl project evidence_directory"
}
lassign $quartus(args) project output
set output [file normalize $output]
file mkdir $output

proc completion_cal_registers {label patterns} {
    set nodes [get_registers -nowarn $patterns]
    if {[get_collection_size $nodes] == 0} {error "Missing fitted $label registers: $patterns"}
    return $nodes
}

proc completion_cal_clock {name period} {
    set clocks [get_clocks -nowarn $name]
    if {[get_collection_size $clocks] != 1} {error "Expected one $name clock"}
    foreach_in_collection clock $clocks {
        if {[get_clock_info -period $clock] != $period} {error "Expected a $period ns $name clock"}
    }
    return $clocks
}

proc completion_cal_checks {} {
    set pcie [completion_cal_clock {pcie|endpoint|native_hip|wys~CORE_CLK_OUT} 4.0]
    set bank [completion_cal_clock {ddr|bank_a_emif|bank_b_emif_core_usr_clk} 5.0]
    set upload {payload_dma|bulk_upload|upload}
    set requester [completion_cal_registers H2C-requester-bit-90 {pcie|shared_rx_capture.data_q?90?*}]
    set accepted [completion_cal_registers H2C-acceptance "$upload|capture_low*"]
    set observed [completion_cal_registers H2C-completion "$upload|capture_completion*"]
    set status [completion_cal_registers H2C-status "$upload|status*"]
    set launch {ddr|a_hmc_launch}
    set raw_cal [completion_cal_registers Bank-A-calibration-success \
        {ddr|bank_a_emif|bank_b_emif|arch|arch_inst|seq_if_inst|afi_cal_success_sync_inst|dreg?1?*}]
    set sampled [completion_cal_registers Bank-A-admission "$launch|calibrated_for_admission*"]
    set spill [completion_cal_registers Bank-A-spill [list "$launch|spill_occupied*" {ddr|a_launch_spill*}]]
    set occupied [completion_cal_registers Bank-A-command-occupancy {ddr|a_native_commands|occupied*}]
    # Raw calibration still suppresses HMC issue and gates producer admission.
    # Only the consume side of command occupancy moves to a sampled boundary.
    return [list \
        [list requester-to-accept $pcie $requester $accepted required] \
        [list accept-to-status $pcie $accepted $status required] \
        [list completion-to-status $pcie $observed $status required] \
        [list requester-to-status $pcie $requester $status forbidden] \
        [list calibration-to-admission $bank $raw_cal $sampled required] \
        [list admission-to-occupancy $bank $sampled $occupied required] \
        [list calibration-to-spill $bank $raw_cal $spill required] \
        [list spill-to-occupancy $bank $spill $occupied required]]
}

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set checks [completion_cal_checks]
    set table [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
    set corners {}
    set failures 0
    try {
        puts $table "group\tcorner\tcheck\tpaths\tlaunch\tcapture\tslack_ns\tdata_delay_ns\treport"
        foreach_in_collection condition [get_available_operating_conditions] {
            set corner [get_operating_conditions_info -display_name $condition]
            set_operating_conditions $condition
            update_timing_netlist
            set index [llength $corners]
            lappend corners $corner
            foreach group $checks {
                lassign $group label clocks from to expectation
                foreach check {setup hold} {
                    set flags [list -$check -from_clock $clocks -to_clock $clocks -from $from -to $to -npaths 1]
                    set paths [get_timing_paths {*}$flags]
                    set count [get_collection_size $paths]
                    if {$count == 0} {
                        puts $table [join [list $label $corner $check 0 {} {} {} {} {}] \t]
                        if {$expectation eq "required"} {incr failures}
                        continue
                    }
                    set report "$label-$index-$check.rpt"
                    foreach_in_collection path $paths {
                        set launch [get_node_info -name [get_path_info -from $path]]
                        set capture [get_node_info -name [get_path_info -to $path]]
                        set slack [get_path_info -slack $path]
                        if {$expectation eq "forbidden" || $slack < 0} {incr failures}
                        puts $table [join [list $label $corner $check $count $launch $capture $slack \
                            [get_path_info -data_delay $path] $report] \t]
                    }
                    report_timing {*}$flags -detail full_path -file [file join $output $report]
                }
            }
        }
    } finally {
        close $table
    }
    set expected {{Fast 900mV 0C Model} {Fast 900mV 100C Model} {Slow 900mV 0C Model} {Slow 900mV 100C Model}}
    if {[lsort $corners] ne [lsort $expected]} {error "Expected four HawkEye timing corners, found $corners"}
    if {$failures} {error "$failures H2C and Bank A timing paths failed"}
    puts "P4_C8_COMPLETION_CALIBRATION_AUDIT_COMPLETE corners=[llength $corners] groups=[llength $checks]"
} finally {
    project_close
}
