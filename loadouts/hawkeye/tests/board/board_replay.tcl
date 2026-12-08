# Entrypoint for Quartus STP. The Python caller holds the shared bench lock.
set board_tools [file dirname [file normalize [info script]]]
source [file join $board_tools hawkeye_jtag_replay.tcl]
source [file join $board_tools p8_trace.tcl]

namespace eval hawkeye_board {}

proc hawkeye_board::with_device {cable device action} {
    package require ::quartus::jtag
    set devices [get_device_names -hardware_name $cable]
    if {[llength $devices] != 1 || [lindex $devices 0] ne $device || ![string match {*10AX048*} $device]} {
        error "The selected cable did not enumerate the expected single HawkEye FPGA"
    }
    open_device -hardware_name $cable -device_name $device
    try {
        device_lock -timeout 10000
        try {{*}$action} finally {device_unlock}
    } finally {close_device}
}

proc hawkeye_board::read_native {instruction} {
    device_virtual_ir_shift -instance_index 0 -ir_value $instruction -no_captured_ir_value
    set word [device_virtual_dr_shift -instance_index 0 -length 32 -value_in_hex]
    if {![regexp {^[[:xdigit:]]{1,8}$} $word]} {error "Invalid native link status word"}
    return [expr "0x$word"]
}

proc hawkeye_board::native_restore_check {} {
    if {[read_native 0] != 0x48455043} {error "Unexpected native link status signature"}
    set good 0
    for {set sample 0} {$sample < 30} {incr sample} {
        set word [read_native 1]
        puts [format "HAWKEYE_RESTORE_LINK sample=%d raw=0x%08x" $sample $word]
        # LTSSM L0, eight active lanes, out of reset, and data link up.
        if {($word & 0x29ff) == 0x290f} {incr good}
        after 100
    }
    if {$good != 30} {error "Restored native image failed L0/x8 qualification"}
    puts "HAWKEYE_BOARD_RESTORE_PASS"
}

proc hawkeye_board::replay {persona generation stream mode watch table} {
    hawkeye_jtag::identify
    hawkeye_jtag::info
    if {[hawkeye_jtag::read_reg 1] != $generation || [hawkeye_jtag::read_reg 2] != $persona} {
        error "Lease replay target persona or generation differs"
    }
    set epoch [hawkeye_jtag::read_reg [expr {0x69 + $stream}]]
    p8_trace::identify $mode
    set callback {}
    if {$watch} {set callback [list p8_trace::watch $mode $generation $epoch]}
    set count 0
    set records [open $table r]
    try {
        while {[gets $records line] >= 0} {
            set row [split $line \t]
            if {[llength $row] ni {10 11}} {error "Malformed replay row"}
            lassign $row sequence pts dts random input output layout prefix size capture_sha keyframe
            if {[hawkeye_jtag::read_reg 1] != $generation || [hawkeye_jtag::read_reg [expr {0x69 + $stream}]] != $epoch} {
                error "Persona generation or stream epoch changed during replay"
            }
            set expected {}
            if {$layout eq "av1-1440p"} {
                if {$keyframe ni {0 1}} {error "Persona 10 needs a keyframe fixture flag"}
                set expected [list $size $keyframe]
            }
            set code [catch {
                hawkeye_jtag::frame $stream $sequence $pts $dts $random $input $output $layout $prefix $callback $expected
            } encoded options]
            if {$mode ne "none" && [catch {p8_trace::dump $mode $generation $epoch} dump_error dump_options]} {
                puts "P8_FIRST_AU_DUMP_FAILED $dump_error"
                if {!$code} {return -options $dump_options $dump_error}
            }
            if {$code} {return -options $options $encoded}
            set actual [lindex [exec sha256sum -- $output] 0]
            if {$encoded != $size || $actual ne $capture_sha} {error "Encoded output differs from the fixture oracle"}
            puts "HAWKEYE_BOARD_FRAME_EXACT $sequence $actual"
            flush stdout
            incr count
        }
    } finally {close $records}
    if {$count == 0} {error "No frames replayed"}
    puts "HAWKEYE_BOARD_REPLAY_PASS $count"
}

if {![info exists ::hawkeye_board_library]} {
    lassign $argv mode cable device
    switch -- $mode {
        chain {
            hawkeye_board::with_device $cable $device {puts HAWKEYE_BOARD_CHAIN_PASS}
        }
        restore-native {
            hawkeye_board::with_device $cable $device hawkeye_board::native_restore_check
        }
        replay {
            hawkeye_board::with_device $cable $device [list hawkeye_board::replay {*}[lrange $argv 3 end]]
        }
        default {error "Expected chain, replay or restore-native mode"}
    }
}
