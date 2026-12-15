# Opt-in J31 transitions on an already-running diagnostic image.
proc exposure_snapshot {} {
    list [readid 1 0x1a 0x0202] [readid 1 0x1a 0x0204]
}
proc group_write {exposure gain} {
    if {$exposure < 4 || $exposure > 2312 || $gain < 0 || $gain > 978} {error "Invalid exposure"}
    wr 0x0104 1
    try {
        wr 0x0202 [expr {$exposure>>8}] [expr {$exposure&255}]
        wr 0x0204 [expr {$gain>>8}] [expr {$gain&255}]
    } finally {wr 0x0104 0}
    set result [exposure_snapshot]
    puts "J31_GROUP_READBACK $result"
    if {$result ne [list $exposure $gain]} {error "Group readback mismatch"}
}

proc av2_transition {test} {
    camdiag::attach 0
    if {[readid 1 0x1a 0x0016] != 0x0477 || [readid 1 0x1a 0x0340] != 2333 ||
        [readid 1 0x1a 0x0600] != 0 || ([readid 1 0x1a 0x0100] >> 8) != 1} {
        error "Expected a running J31 IMX477 at startup30 with pattern disabled"
    }
    set before [exposure_snapshot]
    if {$before ne "2000 928"} {error "Unexpected exposure $before"}
    puts "J31_GROUP_START $before"
    puts "J31_BEFORE_PINS [camdiag::readpins]"
    flush stdout
    after 2000
    if {$test eq "av2-exposure"} {
        try {
            group_write 600 970
            after 1500
        } finally {group_write {*}$before}
    } elseif {$test eq "av2-cut"} {
        try {
            wr 0x0600 0 2
            if {[readid 1 0x1a 0x0600] != 2} {error "Color bar readback mismatch"}
            puts "J31_COLOR_BARS_ON"
            after 1800
        } finally {
            wr 0x0600 0 0
            if {[readid 1 0x1a 0x0600] != 0} {error "Sensor pattern did not clear"}
            puts "J31_COLOR_BARS_OFF"
        }
    } else {error "Unknown transition test"}
    puts "J31_AFTER_PINS [camdiag::readpins]"
}
