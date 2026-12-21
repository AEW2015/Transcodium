load_package project

if {[llength $quartus(args)] != 2} {
    error "Usage: quartus_sh -t verify_settings.tcl project assignments.tsv"
}
lassign $quartus(args) project inventory
set optimizer PERIPHERY_TO_CORE_PLACEMENT_AND_ROUTING_OPTIMIZATION
project_open -revision hawkeye_prores_av1_fit $project
try {
    if {[get_global_assignment -name DEVICE] ne "10AX048E4F29E3SG"} {
        error "Unexpected Arria 10 part"
    }
    set defaults {}
    foreach_in_collection assignment [get_all_quartus_defaults -name $optimizer] {
        lassign $assignment section name value
        if {$name eq $optimizer} {lappend defaults [string toupper $value]}
    }
    if {[lsort -unique $defaults] ne "OFF"} {
        error "Expected registered Quartus Fitter default OFF, got $defaults"
    }
    set global [get_global_assignment -name $optimizer]
    if {$global ne "" && [string toupper $global] ne "OFF"} {
        error "Unexpected effective global periphery optimization setting: $global"
    }
    puts "P2_OPT_DEFAULT OFF"
    puts "P2_OPT_GLOBAL_EFFECTIVE OFF"
    set f [open $inventory r]
    set checks [dict create location 0 optimization 0 absent 0]
    try {
        while {[gets $f line] >= 0} {
            if {$line eq ""} {continue}
            lassign [split $line "\t"] type target expected
            switch -- $type {
                location {set actual [get_location_assignment -to $target]}
                optimization {set actual [get_instance_assignment -name $optimizer -to $target]}
                absent {
                    set actual [get_instance_assignment -name $optimizer -to $target]
                    if {$actual eq ""} {set actual INHERIT}
                }
                default {error "Unknown assignment row type $type"}
            }
            if {$actual ne $expected} {error "$target $type expected $expected, got $actual"}
            puts "P2_OPT_SETTING $type $target $actual"
            dict incr checks $type
        }
    } finally {
        close $f
    }
    if {[dict get $checks location] != 44 || [dict get $checks optimization] != 4
        || [dict get $checks absent] != 43} {
        error "Incomplete canonical-site and optimizer inventory"
    }
    foreach selector {{pcie|application|rx_sample[67]*} {pcie|application|rx_sample[105]*} {pcie|application|rx_sample[139]*}} {
        if {[get_instance_assignment -name PLACE_REGION -to $selector] ne ""} {error "Unexpected region $selector"}
    }
    set link {pcie|link_up_sync}
    if {[get_instance_assignment -name PLACE_REGION -to $link] ne "X6 Y17 X11 Y22"} {
        error "Prior link region changed"
    }
    puts "P2_OPT_COMPLETE 44 4 43"
} finally {
    project_close
}
