package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 2} {error "Expected project stem and new evidence directory"}
lassign $quartus(args) project evidence
file mkdir $evidence
set output [open [file join $evidence held-data-timing.tsv] {WRONLY CREAT EXCL}]
puts $output "corner\tcheck\tslack_ns\tfrom\tto"
project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set from [get_registers -nowarn {*stored_diag*endpoint*|pipelined_readout.held_response_data[*]}]
    set to [get_registers -nowarn {*stored_diag*endpoint*|response_data[*]}]
    if {[get_collection_size $from] != 32 || [get_collection_size $to] != 32} {
        error "The held-readout audit must match the exact 32 source and 32 destination registers"
    }
    set count 0
    foreach_in_collection corner [get_available_operating_conditions] {
        set label [get_operating_conditions_info -display_name $corner]
        set_operating_conditions $corner
        update_timing_netlist
        foreach check {setup hold} {
            set paths [get_timing_paths -$check -from $from -to $to -npaths 1]
            if {[get_collection_size $paths] != 1} {error "Missing timed $check held-data path"}
            foreach_in_collection path $paths {
                set source_name [get_node_info -name [get_path_info -from $path]]
                set destination_name [get_node_info -name [get_path_info -to $path]]
                puts $output [join [list $label $check [get_path_info -slack $path] $source_name $destination_name] \t]
            }
            report_timing -$check -from $from -to $to -npaths 3 -detail full_path \
                -file [file join $evidence "$count-$check.rpt"]
        }
        incr count
    }
    if {$count != 4} {error "Expected four TimeQuest corners"}
    puts "P8_HELD_DATA_PATHS_CAPTURED"
} finally {
    close $output
    project_close
}
