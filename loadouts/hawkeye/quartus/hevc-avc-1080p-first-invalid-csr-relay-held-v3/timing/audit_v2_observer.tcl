package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 2} {
    error "Expected project stem and fresh evidence directory"
}
lassign $quartus(args) project evidence
file mkdir $evidence
set results [open [file join $evidence observer-timing.tsv] {WRONLY CREAT EXCL}]
puts $results "corner\tfield\tregisters\tcheck\tslack_ns\tfrom\tto"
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
        set pipeline_fields {index_q return_q metadata_q data_q index_sample return_sample
                             codec_begin_sample metadata_sample data_sample trace_read_q trace_id_q}
        set monitor_fields {candidate_q keep_q keep_is_lane_q offset_q verify_metadata_q read_q words invalid
                            fault_reasons_q fault_candidate_q fault_ordinal_q fault_offset_q fault_keep_q fault_metadata_q fault_fields}
        foreach field [concat $pipeline_fields $monitor_fields {packet_shadow_entries}] {
            if {$field eq "packet_shadow_entries"} {
                set receivers [get_registers -nowarn {*first_au_trace*packet_shadow*entry*metadata*}]
            } elseif {$field in {trace_read_q trace_id_q}} {
                set receivers [get_registers -nowarn [format {*first_au_trace*packet_shadow*%s*} $field]]
            } elseif {$field in $pipeline_fields} {
                set selector [list [format {*first_au_trace.%s*} $field] [format {*first_au_trace|%s*} $field]]
                set receivers [get_registers -nowarn $selector]
            } else {
                set selector [format {*first_au_trace*observation*|%s*} $field]
                set receivers [get_registers -nowarn $selector]
            }
            set matches [get_collection_size $receivers]
            if {!$matches} {
                puts $results [join [list $label $field $matches missing - - -] \t]
                continue
            }
            foreach check {setup hold} {
                set paths [get_timing_paths -$check -to $receivers -npaths 1]
                if {[get_collection_size $paths] != 1} {
                    puts $results [join [list $label $field $matches $check missing - -] \t]
                    continue
                }
                foreach_in_collection path $paths {
                    set slack [get_path_info -slack $path]
                    set from [get_node_info -name [get_path_info -from $path]]
                    set to [get_node_info -name [get_path_info -to $path]]
                    puts $results [join [list $label $field $matches $check $slack $from $to] \t]
                }
                report_timing -$check -to $receivers -npaths 1 -detail full_path \
                    -file [file join $evidence "$count-$field-$check.rpt"]
            }
        }
        incr count
    }
    if {$count != 4} {error "Expected four TimeQuest corners"}
    puts "P8_OBSERVER_PATHS_CAPTURED"
} finally {
    close $results
    project_close
}
