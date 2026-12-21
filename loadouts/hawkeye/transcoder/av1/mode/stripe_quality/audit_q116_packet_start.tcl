package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 2} {
    error "Usage: quartus_sta -t audit_q116_packet_start.tcl project evidence_directory"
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

    set source {codec_region|codec|stage|source}
    set writer [get_registers -nowarn "$source|source|packet|writer|stage_slots*"]
    set packet_start [get_registers -nowarn "$source|stripe_encoder|packet_start_pending*"]
    set border_prefix "$source|stripe_encoder|packet|frame_encoder|tiles?*?.engine|borders?*?.store"
    set borders [get_registers -nowarn [list "$border_prefix|bottom*" "$border_prefix|state*" "$border_prefix|saved_x*"]]
    foreach {label nodes} [list writer $writer packet_start $packet_start borders $borders] {
        if {[get_collection_size $nodes] == 0} {error "Missing fitted $label registers"}
    }
    set checks [list \
        [list writer-to-local-start $writer $packet_start] \
        [list local-start-to-border $packet_start $borders]]
    set clocks [list -from_clock $codec -to_clock $codec]
    set table [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
    set failures 0
    try {
        puts $table "group	corner	check	source	target	slack_ns	data_delay_ns	report"
        set corners {}
        foreach_in_collection condition [get_available_operating_conditions] {
            set corner [get_operating_conditions_info -display_name $condition]
            set_operating_conditions $condition
            update_timing_netlist
            set index [llength $corners]
            lappend corners $corner
            foreach check {setup hold} {
                set bypass [get_timing_paths -$check {*}$clocks -from $writer -to $borders -npaths 1]
                if {[get_collection_size $bypass] != 0} {
                    incr failures
                    report_timing -$check {*}$clocks -from $writer -to $borders -npaths 1 \
                        -detail full_path -file [file join $output "writer-to-border-bypass-$index-$check.rpt"]
                }
                foreach group $checks {
                    lassign $group label from to
                    set flags [list -$check {*}$clocks -from $from -to $to -npaths 1]
                    set paths [get_timing_paths {*}$flags]
                    if {[get_collection_size $paths] != 1} {error "Missing $label $check path at $corner"}
                    set name "$label-$index-$check.rpt"
                    foreach_in_collection path $paths {
                        set launch [get_node_info -name [get_path_info -from $path]]
                        set target [get_node_info -name [get_path_info -to $path]]
                        set slack [get_path_info -slack $path]
                        if {$slack < 0} {incr failures}
                        puts $table [join [list $label $corner $check $launch $target $slack \
                            [get_path_info -data_delay $path] $name] \t]
                    }
                    report_timing {*}$flags -detail full_path -file [file join $output $name]
                }
            }
        }
        set expected {{Fast 900mV 0C Model} {Fast 900mV 100C Model} {Slow 900mV 0C Model} {Slow 900mV 100C Model}}
        if {[lsort $corners] ne [lsort $expected]} {error "Expected four timing corners, found $corners"}
    } finally {
        close $table
    }
    if {$failures} {error "$failures packet start paths failed setup, hold or bypass checks"}
    puts "P1_REGISTERED_PACKET_START_AUDIT_COMPLETE corners=[llength $corners] groups=[llength $checks]"
} finally {
    project_close
}
