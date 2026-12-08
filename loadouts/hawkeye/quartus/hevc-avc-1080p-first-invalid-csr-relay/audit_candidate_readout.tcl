package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 2} {error "Expected project stem and fresh evidence directory"}
lassign $quartus(args) project evidence
file mkdir $evidence
set output [open [file join $evidence readout-timing.tsv] {WRONLY CREAT EXCL}]
set registers [open [file join $evidence endpoint-registers.tsv] {WRONLY CREAT EXCL}]
puts $output "corner\tinstance\tstage\tbit\tcheck\tslack_ns\tfrom\tto"
puts $registers "instance\tstage\tregister"

proc capture_paths {output evidence corner number instance stage bit selectors} {
    set endpoints [get_registers -nowarn $selectors]
    foreach check {setup hold} {
        set paths [get_timing_paths -$check -to $endpoints -npaths 1]
        if {[get_collection_size $paths] == 0} {
            puts $output [join [list $corner $instance $stage $bit $check missing - -] \t]
            continue
        }
        foreach_in_collection path $paths {
            set slack [get_path_info -slack $path]
            set from [get_node_info -name [get_path_info -from $path]]
            set to [get_node_info -name [get_path_info -to $path]]
            puts $output [join [list $corner $instance $stage $bit $check $slack $from $to] \t]
        }
        report_timing -$check -to $endpoints -npaths 1 -detail full_path \
            -file [file join $evidence "$number-$instance-$stage-$bit-$check.rpt"]
    }
}

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set count 0
    foreach_in_collection corner [get_available_operating_conditions] {
        set label [get_operating_conditions_info -display_name $corner]
        set_operating_conditions $corner
        update_timing_netlist
        foreach {instance instance_name} {21 stored_diag 22 reads_diag 23 tag_diag} {
            foreach {stage suffix} {
                request_address {endpoint*scan*request_bridge*|target_request*}
                readout_bank_capture {endpoint*pipelined_readout*bank_data*}
                readout_bank_select {endpoint*pipelined_readout*bank_select*}
                readout_relay_data {endpoint*pipelined_readout*relay_data*}
                readout_relay_control {endpoint*pipelined_readout*relay_pending*}
                csr_mux_capture {endpoint*|response_data*}
                csr_reply_control {endpoint*|response_valid*}
                memory_mailbox_hold {endpoint*scan*request_bridge*|response_hold*}
                jtag_mailbox_capture {endpoint*scan*request_bridge*|source_response*}
                jtag_scan_shift {endpoint*scan*|scan_word*}
            } {
                if {$instance != 21 && [string match readout_* $stage]} {continue}
                set selector [format {*%s*%s} $instance_name $suffix]
                set names [list]
                foreach_in_collection reg [get_registers -nowarn $selector] {
                    set name [get_node_info -name $reg]
                    if {!$count} {puts $registers [join [list $instance $stage $name] \t]}
                    lappend names $name
                }
                if {![llength $names]} {
                    puts $output [join [list $label $instance $stage all missing missing - -] \t]
                    continue
                }
                capture_paths $output $evidence $label $count $instance $stage all [list $selector]
                if {$stage ni {readout_relay_data csr_mux_capture memory_mailbox_hold jtag_mailbox_capture jtag_scan_shift}} {continue}
                foreach bit {11 22 29 30} {
                    set number [expr {$stage eq "jtag_scan_shift" ? $bit + 32 : $bit}]
                    set bit_selectors [lsearch -all -inline -regexp $names [format {\[%s\]} $number]]
                    if {[llength $bit_selectors]} {
                        capture_paths $output $evidence $label $count $instance $stage $bit $bit_selectors
                    } else {
                        puts $output [join [list $label $instance $stage $bit missing missing - -] \t]
                    }
                }
            }
        }
        incr count
    }
    if {$count != 4} {error "Expected four TimeQuest corners"}
    puts P8_CSR_READOUT_PATHS_CAPTURED
} finally {
    close $output
    close $registers
    project_close
}
