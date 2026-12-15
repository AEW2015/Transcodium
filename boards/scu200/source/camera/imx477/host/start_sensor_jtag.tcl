open_hw_manager
connect_hw_server
set cable *
if {[info exists ::env(SCU200_JTAG_CABLE)]} {set cable $::env(SCU200_JTAG_CABLE)}
set t [get_hw_targets -quiet -filter "NAME =~ \"*/xilinx_tcf/Xilinx/$cable\""]
if {[llength $t] != 1} {error "SCU200 JTAG target not found"}
open_hw_target [lindex $t 0]
set d [get_hw_devices -quiet xcsu200p*]
current_hw_device $d
set probes build/camera/scu200-lite-dma.ltx
set sensor_dir [file dirname [file normalize [info script]]]
set sensor30 0
if {[llength $argv] == 2 && [lindex $argv 0] in {startup startup30 status bars solid scene snapshot av2-exposure av2-cut}} {
    lassign $argv mode probes
    set argv [lrange $argv 0 0]
    set sensor30 [expr {$mode eq "startup30"}]
    if {$mode in {startup startup30}} {set argv {}}
}
if {[lindex $argv 0] in {av2-exposure av2-cut}} {
    if {[llength $argv] != 1 || ![info exists mode] || ![file isfile $probes]} {
        error "AV2 transition tests require mode and matching LTX"
    }
}
set_property PROBES.FILE [file normalize $probes] $d
refresh_hw_device $d
source [file join $sensor_dir camera_i2c.tcl]
proc startbus {p} {
    camdiag::line $p sda 0
    camdiag::scl_high $p
    camdiag::line $p sda 1
    camdiag::line $p scl 1
}
proc sendbyte {p b} {
    for {set i 7} {$i >= 0} {incr i -1} {
        camdiag::line $p sda [expr {!(($b >> $i) & 1)}]
        camdiag::scl_high $p
        camdiag::line $p scl 1
    }
    camdiag::line $p sda 0
    camdiag::scl_high $p
    set a [expr {!([camdiag::readpins] & (2 << (2*($p-1))))}]
    camdiag::line $p scl 1
    if {!$a} {error [format "NACK sending byte %02X on port %d" $b $p]}
}
proc readbyte {p ack} {
    camdiag::line $p sda 0
    set v 0
    for {set i 0} {$i<8} {incr i} {
        camdiag::scl_high $p
        set v [expr {($v << 1) | !!([camdiag::readpins] & (2 << (2*($p-1))))}]
        camdiag::line $p scl 1
    }
    camdiag::line $p sda $ack
    camdiag::scl_high $p
    camdiag::line $p scl 1
    camdiag::line $p sda 0
    return $v
}
proc readid {p addr reg} {
    try {
        startbus $p
        sendbyte $p [expr {$addr<<1}]
        sendbyte $p [expr {($reg>>8)&255}]
        sendbyte $p [expr {$reg&255}]
        startbus $p
        sendbyte $p [expr {($addr<<1)|1}]
        set hi [readbyte $p 1]
        set lo [readbyte $p 0]
        return [expr {($hi<<8) | $lo}]
    } finally {
        camdiag::line $p scl 1
        camdiag::line $p sda 1
        catch {camdiag::scl_high $p}
        camdiag::line $p sda 0
        camdiag::line $p scl 0
    }
}
proc stopbus {} {
    camdiag::line 1 scl 1
    camdiag::line 1 sda 1
    camdiag::scl_high 1
    camdiag::line 1 sda 0
}
proc wr {reg args} {
    try {
        startbus 1
        sendbyte 1 0x34
        sendbyte 1 [expr {$reg>>8}]
        sendbyte 1 [expr {$reg&255}]
        foreach byte $args {sendbyte 1 $byte}
    } finally {
        stopbus
    }
}
proc table {path} {
    set fd [open $path r]
    try {
        set count 0
        while {[gets $fd line]>=0} {
            if {[scan $line "%x %x" reg value] != 2} {continue}
            wr $reg $value
            incr count
            if {($count%50)==0} {puts "J31 wrote $count entries from $path"}
        }
    } finally {
        close $fd
    }
}
if {[lindex $argv 0] in {av2-exposure av2-cut}} {
    try {
        source [file join $sensor_dir av2_transition.tcl]
        av2_transition [lindex $argv 0]
    } finally {close_hw_manager}
    return
}
if {[llength $argv] && [lindex $argv 0] in {tune bars solid scene snapshot chart-exposure status}} {
    camdiag::attach 0
    try {
        if {[readid 1 0x1a 0x0016] != 0x0477} {error "Expected IMX477 on J31"}
        switch [lindex $argv 0] {
            status {
                set seen [expr {[camdiag::readpins] >> 4}]
                set bit 0
                foreach signal {csi_data csi_sof rgb_data rgb_sof rgb_eol input_loss
                                 debayer_ready debayer_error request capture_open source_valid request_error} {
                    puts [format "J31_SEEN_%s=%d" [string toupper $signal] [expr {($seen >> $bit) & 1}]]
                    incr bit
                }
            }
            tune {
                wr 0x0104 1
                wr 0x0202 0x07 0xd0
                wr 0x0204 0x03 0xa0
                wr 0x0104 0
                puts "J31_EXPOSURE_UPDATED"
            }
            chart-exposure {
                if {[llength $argv] != 3} {error "chart-exposure expects exposure lines and analog gain code"}
                lassign [lrange $argv 1 end] exposure gain
                if {$exposure < 4 || $exposure > 2312 || $gain < 0 || $gain > 978} {
                    error "Exposure or gain outside the current 1080p30 mode limits"
                }
                wr 0x0104 1
                try {
                    wr 0x0202 [expr {$exposure>>8}] [expr {$exposure&255}]
                    wr 0x0204 [expr {$gain>>8}] [expr {$gain&255}]
                } finally {wr 0x0104 0}
                set actual_exposure [readid 1 0x1a 0x0202]
                set actual_gain [readid 1 0x1a 0x0204]
                puts [format "J31_CHART_EXPOSURE=%d GAIN=%d" $actual_exposure $actual_gain]
                if {$actual_exposure != $exposure || $actual_gain != $gain} {
                    error "IMX477 chart exposure readback mismatch"
                }
            }
            snapshot {
                foreach reg {0x0016 0x0100 0x0112 0x0114 0x0202 0x0204 0x020e 0x0340 0x0342 0x034c 0x034e 0x0600} {
                    puts [format "DGK_SENSOR_%04X=%04X" $reg [readid 1 0x1a $reg]]
                }
                puts [format "DGK_ORIENTATION=%02x" [expr {[readid 1 0x1a 0x0101] >> 8}]]
            }
            bars - scene {
                set pattern [expr {[lindex $argv 0] eq "bars" ? 2 : 0}]
                wr 0x0600 0 $pattern
                if {[readid 1 0x1a 0x0600] != $pattern} {error "J31 pattern readback mismatch"}
                puts "J31_PATTERN=$pattern"
            }
            solid {
                wr 0x0602 0x0f 0xfc
                wr 0x0604 0x08 0x00
                wr 0x0606 0x04 0x00
                wr 0x0608 0x08 0x00
                wr 0x0600 0 1
            }
        }
    } finally {
        close_hw_manager
    }
    return
}
camdiag::attach
try {
    camdiag::control 1 1 0
    camdiag::control 2 1 0
    set id [readid 1 0x1a 0x0016]
    puts [format "J31_ID=0x%04x" $id]
    if {$id != 0x0477} {error "Expected IMX477 on J31"}
    if {[llength $argv] && [lindex $argv 0] eq "id"} {return}
    camdiag::control 2 0 0
    wr 0x0100 0
    table [file join $sensor_dir common.regs]
    table [file join $sensor_dir 2028x1080.regs]
    wr 0x030e 0 150
    wr 0x0820 0x07 0x08 0 0
    wr 0x0112 12 12
    wr 0x0309 12
    wr 0x3f0d 1
    # HMAX gives 2028 RAW12 pixels time to traverse two 900 Mb/s lanes.
    # Preserve the original 2334-line mode. The optional 2333-line mode
    # removes one blank line for 840 MHz / (12000 * 2333) = 30.004 fps.
    wr 0x0342 0x2e 0xe0
    if {$sensor30} {
        wr 0x0340 0x09 0x1d
        set lines [readid 1 0x1a 0x0340]
        set clocks [readid 1 0x1a 0x0342]
        puts "J31_TIMING frame_lines=$lines line_clocks=$clocks"
        if {$lines != 2333 || $clocks != 12000} {error "Unexpected J31 timing readback"}
    } else {
        wr 0x0340 0x09 0x1e
    }
    wr 0x0202 0x07 0xd0
    wr 0x0204 0x03 0xa0
    wr 0x020e 0x01 0x00
    set exposure [readid 1 0x1a 0x0202]
    set analog_gain [readid 1 0x1a 0x0204]
    set digital_gain [readid 1 0x1a 0x020e]
    puts [format "J31_CALIBRATION exposure=0x%04x analog_gain=0x%04x digital_gain=0x%04x" $exposure $analog_gain $digital_gain]
    if {$exposure != 0x07d0 || $analog_gain != 0x03a0 || $digital_gain != 0x0100} {
        error "IMX477 startup calibration readback mismatch"
    }
    wr 0x0100 1
    puts "J31_STREAM_ENABLED"
} finally {
    close_hw_manager
}
