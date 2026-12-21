package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 2} {
    error "Usage: quartus_sta -t audit_q116_bank_rx_boundaries.tcl project evidence_directory"
}
lassign $quartus(args) project output
set output [file normalize $output]
file mkdir $output

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set bank [get_clocks -nowarn {ddr|bank_a_emif|bank_b_emif_core_usr_clk}]
    set hip [get_clocks -nowarn {pcie|endpoint|native_hip|pld_clk}]
    set pcie [get_clocks -nowarn {pcie|endpoint|native_hip|wys~CORE_CLK_OUT}]
    foreach {clocks period} [list $bank 5.0 $hip 4.0 $pcie 4.0] {
        if {[get_collection_size $clocks] != 1} {error "Expected one clock for each fitted boundary"}
        foreach_in_collection clock $clocks {
            if {[get_clock_info -period $clock] != $period} {error "Unexpected fitted boundary clock period"}
        }
    }
    set ar_launch {codec_region|codec|stage|source|source|bridge|ar|queue|memory_rtl_0|auto_generated|ram_block*~reg1}
    set hip_launch {pcie|endpoint|native_hip|altpcie_a10_hip_pipen1b|wys~pld_clk.reg}
    set ar_ram [get_keepers -nowarn $ar_launch]
    set ar_head [get_registers -nowarn {ddr|a_address_buffer|head*}]
    set hip_source [get_keepers -nowarn $hip_launch]
    set raw_valid [get_registers -nowarn {payload_dma|rx_valid_q*}]
    foreach {label nodes} [list ar-ram $ar_ram ar-head $ar_head hip-source $hip_source raw-valid $raw_valid] {
        if {[get_collection_size $nodes] == 0} {error "Missing fitted $label objects"}
    }
    set checks [list \
        [list bank-a-read-address $bank $bank $ar_ram $ar_head {}] \
        [list hip-raw-valid $hip $pcie $hip_source $raw_valid {|wys|rx_st_valid[0]}]]

    set table [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
    set failures 0
    set corners {}
    try {
        puts $table "group\tcorner\tcheck\tlaunch\tcapture\tslack_ns\tdata_delay_ns\treport"
        foreach_in_collection condition [get_available_operating_conditions] {
            set corner [get_operating_conditions_info -display_name $condition]
            set_operating_conditions $condition
            update_timing_netlist
            set index [llength $corners]
            lappend corners $corner
            foreach group $checks {
                lassign $group label launch_clock capture_clock from to pin
                foreach check {setup hold} {
                    set flags [list -$check -from_clock $launch_clock -to_clock $capture_clock -from $from -to $to -npaths 1]
                    set paths [get_timing_paths {*}$flags]
                    if {[get_collection_size $paths] != 1} {error "Missing $label $check path at $corner"}
                    set report "$label-$index-$check.rpt"
                    set path [file join $output $report]
                    report_timing {*}$flags -detail full_path -file $path
                    if {$pin ne ""} {
                        set file [open $path r]
                        try {
                            if {[string first $pin [read $file]] < 0} {
                                error "Wrong physical HIP receive-valid port in $report"
                            }
                        } finally {
                            close $file
                        }
                    }
                    foreach_in_collection arc $paths {
                        set launch [get_node_info -name [get_path_info -from $arc]]
                        set capture [get_node_info -name [get_path_info -to $arc]]
                        set slack [get_path_info -slack $arc]
                        if {$slack < 0} {incr failures}
                        puts $table [join [list $label $corner $check $launch $capture $slack \
                            [get_path_info -data_delay $arc] $report] \t]
                    }
                }
            }
        }
    } finally {
        close $table
    }
    set expected {{Fast 900mV 0C Model} {Fast 900mV 100C Model} {Slow 900mV 0C Model} {Slow 900mV 100C Model}}
    if {[lsort $corners] ne [lsort $expected]} {error "Incomplete four-corner boundary audit"}
    if {$failures} {error "$failures fitted boundary timing paths failed"}
    puts "P1_BANK_RX_BOUNDARY_AUDIT_COMPLETE corners=[llength $corners] groups=[llength $checks]"
} finally {
    project_close
}
