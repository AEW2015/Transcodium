package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] != 3} {
    error "Usage: quartus_sta -t audit_changed_boundaries.tcl project dma|writer|b-response|upload-control|upload-issue report_directory"
}
lassign $quartus(args) project mode output
set output [file normalize $output]
file mkdir $output
switch $mode {
    dma {
        set checks [list \
            [list previous-c2h-address-to-reader {payload_dma|bulk_download|*read_cdc|addresses*} \
                {codec_region|codec|stage|source|reader|reader|state.PREFETCH*}] \
            [list c2h-descriptor-buffer {payload_dma|bulk_download|*read_cdc|addresses*} \
                {payload_dma|bulk_download|*read_cdc|held_*}] \
            [list c2h-presented-address-to-reader {payload_dma|bulk_download|*read_cdc|mem_ar_valid*} \
                {codec_region|codec|stage|source|reader|reader|state.PREFETCH*}]]
    }
    writer {
        set checks [list \
            [list previous-writer-line-to-idct {codec_region|codec|stage|source|source|packet|writer|stage_line*} \
                {codec_region|codec|stage|source|source|packet|decoder|decode|parallel.workers*|plane|transform|vertical|add_32*}] \
            [list writer-ingress-occupancy-to-idct {codec_region|codec|stage|source|source|packet|writer|write_ingress|occupied*} \
                {codec_region|codec|stage|source|source|packet|decoder|decode|parallel.workers*|plane|transform|vertical|add_32*}]]
    }
    b-response {
        set checks [list \
            [list previous-write-id-to-bridge {payload_dma|*arbitration|write_ids*} \
                {codec_region|codec|stage|source|source|bridge|b|queue|w_gray*}] \
            [list registered-write-response-to-bridge {payload_dma|*arbitration|base_write_return|occupied*} \
                {codec_region|codec|stage|source|source|bridge|b|queue|w_gray*}]]
    }
    upload-control - upload-issue {
        set emif_read {ddr|a_read_buffer|head*}
        set upload_fifo {payload_dma|bulk_upload|crossing?0?.port_cdc|writes|memory_rtl*|auto_generated|ram_block*~reg*}
        set issue_state {payload_dma|bulk_upload|crossing?0?.port_cdc|write_issue|occupied*}
        set checks [list [list emif-read-to-upload-fifo $emif_read $upload_fifo]]
        if {$mode eq "upload-issue"} {
            lappend checks [list emif-read-to-upload-issue $emif_read $issue_state] \
                [list upload-issue-to-fifo $issue_state $upload_fifo]
        }
    }
    default {error "Unknown audit mode $mode"}
}
project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set groups [list]
    foreach check $checks {
        lassign $check label source_pattern target_pattern
        set sources [get_registers -nowarn $source_pattern]
        set targets [get_registers -nowarn $target_pattern]
        set source_count [get_collection_size $sources]
        set target_count [get_collection_size $targets]
        if {$source_count < 1 || $target_count < 1} {
            error "$label collection did not bind ($source_count launch, $target_count capture)"
        }
        lappend groups [list $label $sources $targets $source_count $target_count]
    }
    set table [open [file join $output paths.tsv] {WRONLY CREAT EXCL}]
    try {
        puts $table "label\tcorner\tcheck\tlaunch_count\tcapture_count\tpath_count\tslack_ns\tlaunch\tcapture"
        set corner_index 0
        foreach_in_collection corner [get_available_operating_conditions] {
            set_operating_conditions $corner
            update_timing_netlist
            set name [get_operating_conditions_info -display_name $corner]
            foreach group $groups {
                lassign $group label sources targets source_count target_count
                foreach check {setup hold} {
                    set flags [list -$check -from $sources -to $targets -npaths 1]
                    set paths [get_timing_paths {*}$flags]
                    set count [get_collection_size $paths]
                    if {$mode eq "upload-issue" && $label eq "emif-read-to-upload-fifo" && $count != 0} {
                        error "$label still has a $check path at $name"
                    }
                    if {(($mode eq "upload-control") ||
                         ($mode eq "upload-issue" && $label ne "emif-read-to-upload-fifo")) && $count == 0} {
                        error "$label did not contain the expected $check path at $name"
                    }
                    if {$count == 0} {
                        puts $table [join [list $label $name $check $source_count $target_count 0 {} {} {}] "\t"]
                    }
                    foreach_in_collection path $paths {
                        set launch [get_node_info -name [get_path_info -from $path]]
                        set capture [get_node_info -name [get_path_info -to $path]]
                        puts $table [join [list $label $name $check $source_count $target_count $count \
                            [get_path_info -slack $path] $launch $capture] "\t"]
                    }
                    report_timing {*}$flags -detail full_path -file [file join $output "$label-$corner_index-$check.rpt"]
                }
            }
            incr corner_index
        }
        if {$corner_index != 4} {error "Expected all four timing corners"}
    } finally {
        close $table
    }
} finally {
    project_close
}
