package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] ni {2 3}} {
    error "Usage: quartus_sta -t audit_c8_read_window_storage.tcl project evidence_directory ?h2c-descriptor?"
}
lassign $quartus(args) project output profile
if {$profile ni {{} h2c-descriptor}} {error "Unknown storage timing profile"}
set output [file normalize $output]
file mkdir $output

proc require_storage_registers {label patterns} {
    set nodes [get_registers -nowarn $patterns]
    if {[get_collection_size $nodes] == 0} {
        error "Missing fitted $label registers: $patterns"
    }
    return $nodes
}

proc bank_a_checks {} {
    set bridge {ddr|a_bridge}
    set reader "$bridge|pipelined_read.read_path"
    set valid [require_storage_registers Bank-A-return-valid "$bridge|return_valid*"]
    set data [require_storage_registers Bank-A-return-data "$bridge|return_data*"]
    set words [require_storage_registers Bank-A-private-words "$reader|word_data*"]
    set tags [require_storage_registers Bank-A-return-tag [list "$reader|return_slot*" "$reader|tag_out*" "$reader|return_count*"]]
    set publish [require_storage_registers Bank-A-publication [list "$reader|filled*" "$reader|tag_out*" "$reader|return_count*"]]
    return [list \
        [list valid-to-publication $valid $publish required] \
        [list return-data-to-private-word $data $words required] \
        [list return-tag-to-private-word $tags $words required] \
        [list valid-to-private-word $valid $words forbidden]]
}

proc h2c_descriptor_checks {} {
    set bar {payload_dma|bulk_upload|upload_bar}
    set eop [require_storage_registers shared-RX-EOP {pcie|shared_rx_capture.eop_q*}]
    set selector [require_storage_registers H2C-descriptor-selector "$bar|descriptor_write*"]
    set data [require_storage_registers H2C-descriptor-data "$bar|descriptor_data*"]
    set clear [require_storage_registers H2C-descriptor-clear "$bar|clear_host_descriptor*"]
    set words [require_storage_registers H2C-host-descriptor [list "$bar|stored_host_base*" "$bar|stored_host_span*"]]
    return [list \
        [list eop-to-selector $eop $selector required] \
        [list selector-to-host-descriptor $selector $words required] \
        [list data-to-host-descriptor $data $words required] \
        [list clear-to-host-descriptor $clear $words required] \
        [list eop-to-host-descriptor $eop $words forbidden]]
}

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    if {$profile eq "h2c-descriptor"} {
        set clock_name {pcie|endpoint|native_hip|wys~CORE_CLK_OUT}
        set period 4.0
        set label H2C-descriptor
        set complete P4_C8_H2C_DESCRIPTOR_AUDIT_COMPLETE
        set checks [h2c_descriptor_checks]
    } else {
        set clock_name {ddr|bank_a_emif|bank_b_emif_core_usr_clk}
        set period 5.0
        set label Bank-A-read-storage
        set complete P4_C8_READ_WINDOW_STORAGE_AUDIT_COMPLETE
        set checks [bank_a_checks]
    }
    set domain [get_clocks -nowarn $clock_name]
    if {[get_collection_size $domain] != 1} {error "Expected one $clock_name clock"}
    foreach_in_collection clock $domain {
        if {[get_clock_info -period $clock] != $period} {error "Expected a $period ns $clock_name clock"}
    }
    set clocks [list -from_clock $domain -to_clock $domain]
    set table [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
    set failures 0
    set corners {}
    try {
        puts $table "group\tcorner\tcheck\tpaths\tlaunch\tcapture\tslack_ns\tdata_delay_ns\treport"
        foreach_in_collection condition [get_available_operating_conditions] {
            set corner [get_operating_conditions_info -display_name $condition]
            set_operating_conditions $condition
            update_timing_netlist
            set index [llength $corners]
            lappend corners $corner
            foreach group $checks {
                lassign $group group_name from to expectation
                foreach check {setup hold} {
                    set flags [list -$check {*}$clocks -from $from -to $to -npaths 1]
                    set paths [get_timing_paths {*}$flags]
                    set count [get_collection_size $paths]
                    if {$count == 0} {
                        puts $table [join [list $group_name $corner $check 0 {} {} {} {} {}] \t]
                        if {$expectation eq "required"} {incr failures}
                        continue
                    }
                    set report "$group_name-$index-$check.rpt"
                    foreach_in_collection path $paths {
                        set launch [get_node_info -name [get_path_info -from $path]]
                        set capture [get_node_info -name [get_path_info -to $path]]
                        set slack [get_path_info -slack $path]
                        if {$expectation eq "forbidden" || $slack < 0} {incr failures}
                        puts $table [join [list $group_name $corner $check $count $launch $capture $slack \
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
    if {$failures} {error "$failures $label timing paths failed"}
    puts "$complete corners=[llength $corners] groups=[llength $checks]"
} finally {
    project_close
}
