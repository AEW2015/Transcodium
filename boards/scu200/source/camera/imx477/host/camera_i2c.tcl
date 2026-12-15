# Source in Vivado Tcl after programming mipi-diag.pdi and loading its LTX.
# All state is managed here; do not modify VIO output from the GUI concurrently.
namespace eval camdiag { variable output 0; variable outprobe; variable inprobe; variable vio }
proc camdiag::attach {{initialize 1}} {
    variable outprobe; variable inprobe; variable output; variable vio
    variable hex_digits
    set v [get_hw_vios -quiet]
    if {[llength $v] != 1} {error "Expected one diagnostic VIO, got $v"}
    set vio [lindex $v 0]
    set outprobe [lindex [get_hw_probes -of_objects $vio -filter {TYPE == vio_output}] 0]
    set inprobe [get_hw_probes -of_objects $vio -filter {TYPE == vio_input}]
    if {$outprobe eq "" || $inprobe eq ""} {error "VIO probes missing; load matching LTX"}
    set_property OUTPUT_VALUE_RADIX HEX $outprobe
    foreach probe $inprobe {set_property INPUT_VALUE_RADIX HEX $probe}
    # Vivado requires exactly the probe's number of hex digits, including
    # leading zeros. The compact diagnostic adds a ninth control bit.
    refresh_hw_vio -update_output_values $vio
    set current [get_property OUTPUT_VALUE $outprobe]
    set hex_digits [string length $current]
    if {$hex_digits ni {2 3}} {error "Unexpected camera VIO value width: $current"}
    if {$initialize} {
        set output 0
        camdiag::commit
    } else {
        scan $current %x output
    }
}
proc camdiag::commit {} {
    variable output; variable outprobe; variable vio
    variable hex_digits
    set_property OUTPUT_VALUE [format %0*X $hex_digits $output] $outprobe
    commit_hw_vio $vio
}
proc camdiag::bit {n value} {
    variable output
    if {$value} {set output [expr {$output | (1 << $n)}]} else {set output [expr {$output & ~(1 << $n)}]}
    camdiag::commit
}
proc camdiag::control {port power aux} {
    if {$port ni {1 2} || $power ni {0 1} || $aux ni {0 1}} {error "control port(1|2) power(0|1) aux(0|1)"}
    camdiag::bit [expr {$port-1}] $power
    camdiag::bit [expr {$port+1}] $aux
    after 100
    camdiag::status
}
proc camdiag::status {} {
    variable inprobe; variable output; variable vio
    set pins [camdiag::readpins]
    puts [format "controls=0x%02X  MIPI1 SCL=%d SDA=%d  MIPI2 SCL=%d SDA=%d" $output [expr {$pins&1}] [expr {($pins>>1)&1}] [expr {($pins>>2)&1}] [expr {($pins>>3)&1}]]
    return $pins
}
proc camdiag::line {port signal low} {
    set n [expr {4 + 2*($port-1) + ($signal eq "sda")}]
    camdiag::bit $n $low
}
proc camdiag::readpins {} {
    variable inprobe; variable vio
    refresh_hw_vio $vio
    set pins 0
    foreach probe $inprobe {
        scan [get_property INPUT_VALUE $probe] %x value
        set pins [expr {$pins | ($value << [get_property PROBE_PORT_BITS $probe])}]
    }
    return $pins
}
proc camdiag::scl_high {port} {
    camdiag::line $port scl 0
    for {set i 0} {$i < 20} {incr i} {
        if {[camdiag::readpins] & (1 << (2*($port-1)))} {return}
        after 5
    }
    error "SCL did not rise on port $port (stuck bus or clock stretching)"
}
proc camdiag::probe {port addr} {
    if {$port ni {1 2} || ![string is integer -strict $addr] || $addr < 8 || $addr > 119} {error "probe port(1|2) address(0x08..0x77)"}
    variable output
    if {!($output & (1 << ($port-1)))} {error "port power is disabled"}
    set shift [expr {2*($port-1)}]
    try {
        camdiag::line $port sda 0
        camdiag::scl_high $port
        if {!([camdiag::readpins] & (2 << $shift))} {error "SDA is low before START"}
        camdiag::line $port sda 1
        camdiag::line $port scl 1
        set byte [expr {$addr << 1}]
        for {set bit 7} {$bit >= 0} {incr bit -1} {
            camdiag::line $port sda [expr {!(($byte >> $bit) & 1)}]
            camdiag::scl_high $port
            camdiag::line $port scl 1
        }
        camdiag::line $port sda 0
        camdiag::scl_high $port
        set ack [expr {!([camdiag::readpins] & (2 << $shift))}]
        camdiag::line $port scl 1
        camdiag::line $port sda 1
        camdiag::scl_high $port
        camdiag::line $port sda 0
        puts [format "MIPI%d address 0x%02X: %s" $port $addr [expr {$ack ? "ACK" : "no ACK"}]]
        return $ack
    } finally {
        camdiag::line $port sda 0
        camdiag::line $port scl 0
    }
}
puts "Commands: camdiag::attach; camdiag::control PORT POWER AUX; camdiag::status; camdiag::probe PORT ADDRESS"
