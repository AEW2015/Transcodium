package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 2} {
    error "Usage: quartus_sta -t audit_q116_chroma_capture.tcl project evidence_directory"
}
lassign $quartus(args) project output
set output [file normalize $output]
file mkdir $output

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set codec [get_clocks -nowarn clk_125m]
    if {[get_collection_size $codec] != 1} {error "Expected one codec clock"}
    foreach_in_collection clock $codec {
        if {[get_clock_info -period $clock] != 8.0} {error "Expected the 125 MHz codec clock"}
    }

    set stripe {codec_region|codec|stage|source|stripe_encoder}
    set tiles {}
    foreach tile {0 1} {
        set ram [format {%s|buffer|tiles?%d?.banks?[01]?.mem_*|auto_generated|ram_block*~reg[01]} $stripe $tile]
        set core [format {%s|packet|frame_encoder|tiles?%d?.engine|tile|chroma|engine|scanned|reconstruction|transform|encode_transform|transform|core} $stripe $tile]
        set capture [list "$core|chroma_capture.residual_q*" "$core|chroma_capture.lanes?*?.residual_q*"]
        set storage "$core|memories?*?.storage_*|auto_generated|ram_block*~reg\[01\]"
        set source [get_keepers -nowarn $ram]
        set residue [get_registers -nowarn $capture]
        set target [get_keepers -nowarn $storage]
        if {[get_collection_size $source] == 0 || [get_collection_size $residue] < 36 ||
            [get_collection_size $target] == 0} {
            error "Missing fitted stripe RAM, chroma residual registers or transform RAM in tile $tile"
        }
        lappend tiles [list $tile $source $residue $target]
    }

    set clocks [list -from_clock $codec -to_clock $codec]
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
            foreach entry $tiles {
                lassign $entry tile source residue target
                set groups [list [list tile$tile-ram-to-residual $source $residue] \
                                 [list tile$tile-residual-to-storage $residue $target]]
                foreach check {setup hold} {
                    set bypass [list -$check {*}$clocks -from $source -to $target -npaths 1]
                    if {[get_collection_size [get_timing_paths {*}$bypass]] != 0} {
                        incr failures
                        report_timing {*}$bypass -detail full_path -file [file join $output "tile$tile-bypass-$index-$check.rpt"]
                    }
                    foreach group $groups {
                        lassign $group label from to
                        set flags [list -$check {*}$clocks -from $from -to $to -npaths 1]
                        set paths [get_timing_paths {*}$flags]
                        if {[get_collection_size $paths] != 1} {error "Missing $label $check path at $corner"}
                        set report "$label-$index-$check.rpt"
                        foreach_in_collection arc $paths {
                            set launch [get_node_info -name [get_path_info -from $arc]]
                            set capture [get_node_info -name [get_path_info -to $arc]]
                            set slack [get_path_info -slack $arc]
                            if {$slack < 0} {incr failures}
                            puts $table [join [list $label $corner $check $launch $capture $slack \
                                [get_path_info -data_delay $arc] $report] \t]
                        }
                        report_timing {*}$flags -detail full_path -file [file join $output $report]
                    }
                }
            }
        }
    } finally {
        close $table
    }
    set expected {{Fast 900mV 0C Model} {Fast 900mV 100C Model} {Slow 900mV 0C Model} {Slow 900mV 100C Model}}
    if {[lsort $corners] ne [lsort $expected]} {error "Incomplete four-corner chroma capture audit"}
    if {$failures} {error "$failures chroma capture timing or bypass checks failed"}
    puts "P1_CHROMA_CAPTURE_AUDIT_COMPLETE corners=[llength $corners] tiles=[llength $tiles]"
} finally {
    project_close
}
