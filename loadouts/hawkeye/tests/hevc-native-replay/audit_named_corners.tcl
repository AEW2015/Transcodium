package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 2} {
    error "Usage: quartus_sta -t audit_named_corners.tcl project report_directory"
}
lassign $quartus(args) project output
set output [file normalize $output]
file mkdir $output

proc bound_registers {name patterns} {
    set collection [get_registers -nowarn $patterns]
    if {[get_collection_size $collection] == 0} {
        error "Unbound register family $name at $patterns"
    }
    return $collection
}

proc bound_clock {name period} {
    set clocks [get_clocks [list $name]]
    if {[get_collection_size $clocks] != 1} {
        error "Expected one clock for $name"
    }
    foreach_in_collection clock $clocks {
        if {abs([get_clock_info -period $clock] - $period) > 0.001} {
            error "Unexpected clock period for $name"
        }
    }
    return $clocks
}

proc capture_scope {scope clock launch latch require_path corner output table} {
    set setup_args [list -from_clock $clock -to_clock $clock -to $latch -npaths 1]
    set sources all_clocked
    if {$launch ne ""} {
        lappend setup_args -from $launch
        set sources [get_collection_size $launch]
    }
    foreach check {setup hold} {
        set found [get_timing_paths -$check {*}$setup_args]
        set size [get_collection_size $found]
        set reports ""
        set slack ""
        set source ""
        set target ""
        if {$size == 0 && $require_path} {
            error "Expected a positive-control timing path for $scope $check at $corner"
        }
        if {$size > 0} {
            set index [string map {" " _} $corner]
            set reports "$scope-$index-$check.rpt"
            foreach_in_collection path $found {
                set source [get_node_info -name [get_path_info -from $path]]
                set target [get_node_info -name [get_path_info -to $path]]
                set slack [get_path_info -slack $path]
            }
            report_timing -$check {*}$setup_args -detail full_path -file [file join $output $reports]
        }
        puts $table [join [list $scope $corner $check $sources [get_collection_size $latch] \
                           $size $source $target $slack $reports] \t]
    }
}

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist

    set pcie [bound_clock {pcie|endpoint|native_hip|wys~CORE_CLK_OUT} 4.0]
    set bank_a [bound_clock {ddr|bank_a_emif|bank_b_emif_core_usr_clk} 5.0]
    set link [bound_registers link {pcie|link_up_sync*}]
    set packet_data [bound_registers packet_data {payload_dma|native_tx|hip_tx_tlp*}]
    set packet_valid [bound_registers packet_valid {payload_dma|native_tx|hip_tx_valid*}]
    set return_valid [bound_registers return_valid {ddr|a_bridge|return_valid*}]
    set pio_payload [bound_registers pio_payload {a_host_arbiter|address* a_host_arbiter|value*}]
    set pio_state [bound_registers pio_state {a_host_arbiter|state*}]

    set table [open [file join $output named-paths.tsv] w]
    try {
        puts $table "scope\tcorner\tcheck\tlaunch_nodes\tcapture_nodes\tpaths\tsource\ttarget\tslack_ns\treport"
        set seen [list]
        foreach_in_collection corner [get_available_operating_conditions] {
            set name [get_operating_conditions_info -display_name $corner]
            set_operating_conditions $corner
            update_timing_netlist
            capture_scope pcie-link-to-packet-data $pcie $link $packet_data 0 $name $output $table
            capture_scope pcie-link-to-packet-valid $pcie $link $packet_valid 0 $name $output $table
            capture_scope pcie-all-to-packet-data $pcie "" $packet_data 1 $name $output $table
            capture_scope bank-a-return-to-pio-payload $bank_a $return_valid $pio_payload 0 $name $output $table
            capture_scope bank-a-return-to-pio-state $bank_a $return_valid $pio_state 0 $name $output $table
            capture_scope bank-a-all-to-pio-payload $bank_a "" $pio_payload 1 $name $output $table
            lappend seen $name
        }
        set expected {{Slow 900mV 100C Model} {Slow 900mV 0C Model} {Fast 900mV 100C Model} {Fast 900mV 0C Model}}
        if {[lsort $seen] ne [lsort $expected]} {
            error "Incorrect named TimeQuest operating corners: $seen"
        }
        puts "P2_NAMED_FOUR_CORNER_COMPLETE corners=[llength $seen]"
    } finally {
        close $table
    }
} finally {
    project_close
}
