load_package project
if {[llength $quartus(args)] != 2} {
    error "Usage: quartus_sh -t verify_settings.tcl project placements.tsv"
}
lassign $quartus(args) project inventory
project_open -revision hawkeye_prores_av1_fit $project
try {
    if {[get_global_assignment -name DEVICE] ne "10AX048E4F29E3SG"} {
        error "Unexpected Arria 10 part"
    }
    set handle [open $inventory r]
    set count 0
    try {
        while {[gets $handle line] >= 0} {
            if {$line eq ""} {continue}
            lassign [split $line "\t"] type target expected
            switch -- $type {
                location {
                    set readback [get_location_assignment -to $target]
                }
                optimization {
                    set readback [get_instance_assignment -name PERIPHERY_TO_CORE_PLACEMENT_AND_ROUTING_OPTIMIZATION -to $target]
                }
                region {
                    set readback [get_instance_assignment -name PLACE_REGION -to $target]
                }
                default {error "Unknown placement row type $type"}
            }
            if {$readback ne $expected} {error "$target $type expected $expected, got $readback"}
            puts "P2_V6_SETTING $type $target $readback"
            incr count
        }
    } finally {
        close $handle
    }
    if {$count != 74} {error "Expected 37 capture locations and 37 optimization settings"}
    foreach selector {{pcie|application|rx_sample[67]*} {pcie|application|rx_sample[105]*} {pcie|application|rx_sample[139]*}} {
        if {[get_instance_assignment -name PLACE_REGION -to $selector] ne ""} {
            error "Removed capture-family region is present: $selector"
        }
        puts "P2_V6_RECOVERY_REGION_REMOVED $selector"
    }
    set link {pcie|link_up_sync}
    if {[get_instance_assignment -name PLACE_REGION -to $link] ne "X6 Y17 X11 Y22"} {
        error "Existing direct-link region was modified"
    }
    puts "P2_V6_SETTINGS_READBACK_COMPLETE count=$count"
} finally {
    project_close
}
