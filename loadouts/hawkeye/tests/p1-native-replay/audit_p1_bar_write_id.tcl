package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] ni {2 3}} {
    error "Usage: quartus_sta -t audit_p1_bar_write_id.tcl project evidence_directory ?readback-stage?"
}
lassign $quartus(args) project output readback
if {$readback ni {{} readback-stage}} {error "Unknown readback audit mode: $readback"}
set output [file normalize $output]
file mkdir $output

proc verified_clock {name period} {
    set clocks [get_clocks $name]
    if {[get_collection_size $clocks] != 1} {error "Missing or ambiguous clock $name"}
    foreach_in_collection clock $clocks {
        if {[get_clock_info -period $clock] != $period} {error "Unexpected period for $name"}
    }
    return $clocks
}

proc audit_path {table label clock targets condition corner_index output} {
    set count [get_collection_size $targets]
    if {$count == 0} {error "No routed registers matched $label"}
    foreach check {setup hold} {
        set paths [get_timing_paths -$check -from_clock $clock -to_clock $clock -to $targets -npaths 1]
        if {[get_collection_size $paths] != 1} {error "Missing $check path to $label at $condition"}
        set report "$label-$corner_index-$check.rpt"
        foreach_in_collection path $paths {
            set source [get_node_info -name [get_path_info -from $path]]
            set target [get_node_info -name [get_path_info -to $path]]
            puts $table [join [list $label $condition $check $count $source $target [get_path_info -slack $path] $report] \t]
        }
        report_timing -$check -from_clock $clock -to_clock $clock -to $targets -npaths 1 \
            -detail full_path -file [file join $output $report]
    }
}

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set pcie [verified_clock {pcie|endpoint|native_hip|wys~CORE_CLK_OUT} 4.0]
    set bank_a [verified_clock {ddr|bank_a_emif|bank_b_emif_core_usr_clk} 5.0]
    set bank_nodes [get_registers -nowarn {payload_dma|banks[0].arbitration|*}]
    if {[get_collection_size $bank_nodes] == 0} {
        set bank_nodes [get_registers -nowarn {payload_dma|*}]
    }
    set write_id_names {}
    set write_control_names {}
    set names [open [file join $output bank-a-arbiter-registers.txt] {WRONLY CREAT EXCL}]
    try {
        foreach_in_collection node $bank_nodes {
            set name [get_node_info -name $node]
            if {[string first {payload_dma|banks[0].arbitration|} $name] != 0} {continue}
            puts $names $name
            if {[string first write_ids $name] >= 0} {lappend write_id_names $name}
            if {[regexp {\|write_(count|head|tail)} $name]} {lappend write_control_names $name}
        }
    } finally {
        close $names
    }
    set local [get_registers -nowarn {pcie|application|completion_local_data*}]
    set mailbox [get_registers -nowarn {pcie|application|completion_mailbox_data*}]
    if {[llength $write_id_names]} {set write_id [get_registers -nowarn $write_id_names]}
    if {[llength $write_control_names]} {set write_control [get_registers -nowarn $write_control_names]}
    set verify_groups [get_registers -nowarn {ddr|a_bridge|mismatch_groups*}]
    if {$readback eq "readback-stage"} {
        set verify_head [get_registers -nowarn {ddr|a_bridge|verify_head*}]
        set verify_stage [get_registers -nowarn {ddr|a_bridge|*verification_arrived*}]
    }
    puts "P1_BANK_A_WRITE_ID_REGISTERS count=[llength $write_id_names]"
    puts "P1_BANK_A_WRITE_CONTROL_REGISTERS count=[llength $write_control_names]"
    set table [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
    try {
        puts $table "group\tcorner\tcheck\tendpoint_count\tsource\ttarget\tslack_ns\treport"
        set corners 0
        foreach_in_collection condition [get_available_operating_conditions] {
            set name [get_operating_conditions_info -display_name $condition]
            set_operating_conditions $condition
            update_timing_netlist
            audit_path $table bar-local $pcie $local $name $corners $output
            audit_path $table bar-mailbox $pcie $mailbox $name $corners $output
            if {[info exists write_id]} {
                audit_path $table bank-a-write-id $bank_a $write_id $name $corners $output
            }
            if {[info exists write_control]} {
                audit_path $table bank-a-write-control $bank_a $write_control $name $corners $output
            }
            audit_path $table bank-a-readback-compare $bank_a $verify_groups $name $corners $output
            if {$readback eq "readback-stage"} {
                audit_path $table bank-a-verify-head $bank_a $verify_head $name $corners $output
                audit_path $table bank-a-verify-stage $bank_a $verify_stage $name $corners $output
            }
            incr corners
        }
        if {$corners != 4} {error "Expected four TimeQuest operating corners, found $corners"}
    } finally {
        close $table
    }
    report_clocks -file [file join $output clocks.rpt]
    puts "P1_BAR_WRITE_ID_AUDIT_COMPLETE corners=$corners"
} finally {
    project_close
}
