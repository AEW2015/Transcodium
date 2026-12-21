package require ::quartus::project
package require ::quartus::sta
if {[llength $quartus(args)] != 2} {
    error "Usage: quartus_sta -t audit_v19_pio_read_word.tcl project report_directory"
}
lassign $quartus(args) project output
set output [file normalize $output]
file mkdir $output

proc inspect_registered_path {scope launch latch clock corner output table} {
    set from_args {}
    if {$launch ne ""} {set from_args [list -from $launch]}
    foreach check {setup hold} {
        set paths [get_timing_paths -$check -from_clock $clock -to_clock $clock {*}$from_args -to $latch -npaths 1]
        if {[get_collection_size $paths] != 1} {error "No timing path for $scope $check at $corner"}
        set index [string map {" " _} $corner]
        set details "$scope-$index-$check.rpt"
        foreach_in_collection path $paths {
            set from [get_node_info -name [get_path_info -from $path]]
            set to [get_node_info -name [get_path_info -to $path]]
            puts $table [join [list $scope $corner $check $from $to [get_path_info -slack $path] $details] \t]
        }
        report_timing -$check -from_clock $clock -to_clock $clock {*}$from_args -to $latch -npaths 1 \
            -detail full_path -file [file join $output $details]
    }
}

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set memory_clock [get_clocks {ddr|bank_a_emif|bank_b_emif_core_usr_clk}]
    set ar_empty [get_registers -nowarn {codec_region|persona_a|core|source|source|bridge|ar|queue|empty*}]
    set read_data [get_registers -nowarn {a_host_arbiter|reply_read_data*}]
    set data_mask [get_registers -nowarn {a_host_arbiter|reply_has_read_data*}]
    if {[get_collection_size $memory_clock] != 1 || [get_collection_size $ar_empty] < 1 ||
        [get_collection_size $read_data] < 32 || [get_collection_size $data_mask] < 1} {
        error "Missing Bank A AR empty, 32 reply payload bits or reply data-mask clock scope"
    }
    foreach_in_collection clock $memory_clock {
        if {[get_clock_info -period $clock] != 5.0} {error "Expected a 200 MHz Bank A user clock"}
    }
    set table [open [file join $output paths.tsv] w]
    set separation [open [file join $output isolation.tsv] w]
    try {
        puts $separation "corner\tcheck\tformer_path_count"
        puts $table "scope\tcorner\tcheck\tsource\ttarget\tslack_ns\treport"
        set corners 0
        foreach_in_collection corner [get_available_operating_conditions] {
            set name [get_operating_conditions_info -display_name $corner]
            set_operating_conditions $corner
            update_timing_netlist
            # Capture all same-clock read-word inputs. Audit the previous AR
            # arbitration path separately, and report whether it was removed.
            inspect_registered_path bank-a-pio-read-payload "" $read_data $memory_clock $name $output $table
            foreach check {setup hold} {
                set remaining [get_timing_paths -$check -from_clock $memory_clock -to_clock $memory_clock \
                                   -from $ar_empty -to $read_data -npaths 1]
                puts $separation [join [list $name $check [get_collection_size $remaining]] \t]
                if {[get_collection_size $remaining] > 0} {
                    report_timing -$check -from_clock $memory_clock -to_clock $memory_clock -from $ar_empty \
                        -to $read_data -npaths 1 -detail full_path -file [file join $output "former-arc-$corners-$check.rpt"]
                }
            }
            inspect_registered_path bank-a-pio-arbitration-to-mask $ar_empty $data_mask $memory_clock $name $output $table
            incr corners
        }
        if {$corners != 4} {error "Expected four TimeQuest operating corners"}
        puts "V19_BANK_A_PIO_READ_PAYLOAD_BOUND four_corners=4"
    } finally {
        close $separation
        close $table
    }
} finally {
    project_close
}
