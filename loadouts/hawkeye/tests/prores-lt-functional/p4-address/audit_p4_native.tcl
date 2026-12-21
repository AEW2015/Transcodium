package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 2} {
    error "Usage: quartus_sta -t audit_p4_native.tcl project evidence_directory"
}
lassign $quartus(args) project output
set output [file normalize $output]

proc clock_at {name period} {
    set clocks [get_clocks -nowarn $name]
    if {[get_collection_size $clocks] != 1} {error "Missing or ambiguous clock $name"}
    foreach_in_collection clock $clocks {
        if {[get_clock_info -period $clock] != $period} {error "Unexpected period for $name"}
    }
    return $clocks
}

proc audit_group {table label clock targets condition index output} {
    set count [get_collection_size $targets]
    if {$count == 0} {error "No routed targets for $label"}
    foreach check {setup hold} {
        set paths [get_timing_paths -$check -from_clock $clock -to_clock $clock -to $targets -npaths 1]
        if {[get_collection_size $paths] != 1} {error "Missing $check to $label at $condition"}
        set report "$label-$index-$check.rpt"
        foreach_in_collection path $paths {
            set source [get_node_info -name [get_path_info -from $path]]
            set target [get_node_info -name [get_path_info -to $path]]
            puts $table [join [list $label $condition $check $count $source $target [get_path_info -slack $path] $report] \t]
        }
        report_timing -$check -from_clock $clock -to_clock $clock -to $targets -npaths 1 \
            -detail full_path -file [file join $output $report]
    }
}

file mkdir $output
project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set bar [clock_at {pcie|endpoint|native_hip|wys~CORE_CLK_OUT} 4.0]
    set bank [clock_at {ddr|bank_a_emif|bank_b_emif_core_usr_clk} 5.0]
    set codec [clock_at clk_125m 8.0]
    set groups [list \
        [list native-h2c-packet-halves $bar [get_registers -nowarn {payload_dma|bulk_upload|upload|packet_halves*}]] \
        [list bank-a-read-address $bank [get_registers -nowarn {ddr|a_address_buffer|head*}]] \
        [list bank-a-read-return $bank [get_registers -nowarn {payload_dma|*arbitration|base_read_return|*}]] \
        [list native-c2h-core $bar [get_registers -nowarn {payload_dma|bulk_download|*read_cdc|core_remaining*}]] \
        [list native-c2h-bank-a $bank [get_registers -nowarn {payload_dma|bulk_download|*read_cdc|mem_remaining*}]] \
        [list codec-egress $codec [get_registers -nowarn {codec_region|codec|stage|writer|pending_b*}]]]
    set table [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
    try {
        puts $table "group\tcorner\tcheck\tendpoint_count\tsource\ttarget\tslack_ns\treport"
        set corner 0
        foreach_in_collection condition [get_available_operating_conditions] {
            set name [get_operating_conditions_info -display_name $condition]
            set_operating_conditions $condition
            update_timing_netlist
            foreach group $groups {
                lassign $group label clock targets
                audit_group $table $label $clock $targets $name $corner $output
            }
            incr corner
        }
        if {$corner != 4} {error "Expected four TimeQuest operating corners, found $corner"}
    } finally {
        close $table
    }
    report_clocks -file [file join $output clocks.rpt]
    report_sdc -ignored -file [file join $output ignored-sdc.rpt]
    report_clock_transfers -file [file join $output clock-transfers.rpt]
    puts "P4_NATIVE_TIMING_AUDIT_COMPLETE corners=$corner"
} finally {
    project_close
}
