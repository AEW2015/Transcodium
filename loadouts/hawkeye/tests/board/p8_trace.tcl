# Passive diagnostics for the fixed first access unit on P8 trace images.
namespace eval p8_trace {
    variable upload_snapshot 0
}

proc p8_trace::watch {mode generation epoch words total} {
    variable upload_snapshot
    if {$total != 487} {error "P8 watch requires a 1,945-byte packet"}
    if {$words > 16 && $words != $total} {return}
    set cursor [expr {([hawkeye_jtag::read_reg 0x71] << 32) | [hawkeye_jtag::read_reg 0x70]}]
    if {$cursor != $words * 4} {error "P8 input cursor disagreed with completed writes"}
    set saved $::hawkeye_jtag::instance
    try {
        set ::hawkeye_jtag::instance 21
        hawkeye_jtag::select 1
        set flags [hawkeye_jtag::read_reg 0x29]
        puts [format "P8_FIRST_AU_UPLOAD_WATCH words=%d cursor=%d flags=0x%08x" $words $cursor $flags]
        if {$mode eq "first-invalid" && !$upload_snapshot && ($flags & 0x30000000)} {
            set captured {}
            for {set address 0x2c} {$address <= 0x31} {incr address} {
                lappend captured [hawkeye_jtag::read_reg $address]
            }
            if {[lindex $captured 0] != 0x50384631 || !([lindex $captured 1] & 0x80000000)} {
                error "P8 upload flags lack a valid first-invalid snapshot"
            }
            puts [format "P8_FIRST_INVALID_UPLOAD_CONTEXT %u %u 0" $generation $epoch]
            set address 0x2c
            foreach value $captured {
                puts [format "P8_FIRST_INVALID_UPLOAD_RAW 0 21 %02x %08x" $address $value]
                incr address
            }
            puts [format "P8_FIRST_INVALID_UPLOAD_PASS words=%d cursor=%d flags=0x%08x" $words $cursor $flags]
            set upload_snapshot 1
        }
    } finally {
        set ::hawkeye_jtag::instance $saved
        hawkeye_jtag::select 1
    }
    flush stdout
}

proc p8_trace::identify {mode} {
    variable upload_snapshot
    set upload_snapshot 0
    if {$mode eq "none"} {return}
    set saved $::hawkeye_jtag::instance
    try {
        foreach {index address magic} {21 40 0x50385331 22 40 0x50384431 23 0 0x50385431} {
            set ::hawkeye_jtag::instance $index
            hawkeye_jtag::select 1
            if {[hawkeye_jtag::read_reg $address] != $magic} {error "Unexpected P8 trace schema"}
        }
        if {$mode eq "first-invalid"} {
            set ::hawkeye_jtag::instance 21
            hawkeye_jtag::select 1
            if {[hawkeye_jtag::read_reg 0x2c] != 0x50384631} {error "Unexpected P8 first-invalid schema"}
        }
    } finally {
        set ::hawkeye_jtag::instance $saved
        hawkeye_jtag::select 1
    }
}

proc p8_trace::dump {mode generation epoch} {
    set saved $::hawkeye_jtag::instance
    try {
        foreach {index words magic_address magic} {
            21 44 40 0x50385331
            22 44 40 0x50384431
            23 8 0 0x50385431
        } {
            set ::hawkeye_jtag::instance $index
            hawkeye_jtag::select 1
            set captured [list]
            for {set address 0} {$address < $words} {incr address} {
                lappend captured [hawkeye_jtag::read_reg $address]
            }
            if {[lindex $captured $magic_address] != $magic} {error "Unexpected P8 trace schema"}
            set address 0
            foreach value $captured {
                puts [format "P8_FIRST_AU 0 %d %02x %08x" $index $address $value]
                incr address
            }
            if {$index == 21 && $mode eq "first-invalid"} {
                for {set address 0x2c} {$address <= 0x31} {incr address} {
                    puts [format "P8_FIRST_INVALID_RAW 0 21 %02x %08x" $address [hawkeye_jtag::read_reg $address]]
                }
            }
            if {$index == 23 && ([lindex $captured 2] != 0 || [lindex $captured 3] != $epoch ||
                                  [lindex $captured 4] != $generation)} {
                error "P8 trace tag differs from the accepted sequence-zero descriptor"
            }
        }
        puts [format "P8_FIRST_AU_EXPECTED_TAG %u %u 0" $generation $epoch]
        puts "P8_FIRST_AU_DUMP_PASS"
    } finally {
        set ::hawkeye_jtag::instance $saved
        hawkeye_jtag::select 1
    }
}
