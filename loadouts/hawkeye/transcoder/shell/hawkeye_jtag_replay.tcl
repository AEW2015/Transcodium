# Quartus System Console's JTAG Tcl interface to the static codec mailbox.
namespace eval hawkeye_jtag {
    variable instance 2
    variable ack 0x4000000000000000
    variable max_packet 0x800000
}

proc hawkeye_jtag::select {instruction} {
    variable instance
    device_virtual_ir_shift -instance_index $instance -ir_value $instruction -no_captured_ir_value
}

proc hawkeye_jtag::scan_word {bits} {
    variable instance
    set result [device_virtual_dr_shift -instance_index $instance -length 64 -value_in_hex \
        -dr_value [format %016llx $bits]]
    if {![regexp {^[[:xdigit:]]{1,16}$} $result]} {error "Invalid HawkEye JTAG reply $result"}
    return [expr "0x$result"]
}

proc hawkeye_jtag::transfer {write address data} {
    variable ack
    set request [expr {(1 << 63) | ($write << 40) | ($address << 32) | ($data & 0xffffffff)}]
    set status [scan_word $request]
    if {($status & 15) != 1} {error "HawkEye JTAG mailbox wasn't idle at submit ($status)"}
    set limit [expr {[clock milliseconds] + 3000}]
    while {[clock milliseconds] < $limit} {
        set status [scan_word $ack]
        if {$status & 8} {error "HawkEye JTAG mailbox overrun"}
        if {$status & 2} {
            if {$status & 4} {error [format "HawkEye mailbox rejected register 0x%02x" $address]}
            return [expr {($status >> 32) & 0xffffffff}]
        }
    }
    error [format "HawkEye mailbox timed out at register 0x%02x" $address]
}

proc hawkeye_jtag::read_reg {address} {return [transfer 0 $address 0]}
proc hawkeye_jtag::write_reg {address word} {transfer 1 $address $word}

proc hawkeye_jtag::address {offset} {
    write_reg 0x70 [expr {$offset & 0xffffffff}]
    write_reg 0x71 [expr {$offset >> 32}]
}

proc hawkeye_jtag::field {packed offset width} {
    return [expr {($packed >> $offset) & ((1 << $width) - 1)}]
}

proc hawkeye_jtag::output_window {layout} {
    switch -- $layout {
        av1 {return {0xb40000 65536}}
        pcm1080 {return {0xb40000 0x4c0000}}
        pcm1440 {return {0x800000 0x800000}}
        default {error "Unknown HawkEye replay layout $layout"}
    }
}

proc hawkeye_jtag::descriptor {stream sequence pts dts random generation epoch bytes {layout av1}} {
    set base [expr {$stream * 0x40000000}]
    lassign [output_window $layout] offset capacity
    return [expr {($random << 1) | ($dts << 2) | ($pts << 66) | ($capacity << 130) |
        ($bytes << 162) | (($base + $offset) << 194) | ($base << 258) |
        (($stream + 10) << 322) | ($stream << 354) | ($sequence << 386) |
        ($epoch << 418) | ($generation << 450)}]
}

proc hawkeye_jtag::identify {} {
    select 0
    if {[scan_word 0] != 0x484a4d31} {error "The loaded FPGA image has no HawkEye JTAG mailbox"}
    select 1
    if {[read_reg 0] != 0x48534331} {error "Unexpected HawkEye mailbox CSR signature"}
}

proc hawkeye_jtag::info {} {
    puts [format "HAWKEYE_JTAG generation=%u persona=%u control=0x%08x streams=0x%08x" \
        [read_reg 1] [read_reg 2] [read_reg 3] [read_reg 0x68]]
}

proc hawkeye_jtag::frame {stream sequence pts dts random input output {layout av1} {prefix 0} {upload_watch {}}} {
    variable max_packet
    lassign [output_window $layout] output_offset output_capacity
    if {$prefix ni {0 64} || ($prefix && $layout ni {pcm1080 pcm1440})} {
        error "The prefix capture requires a 64-byte PCM prefix"
    }
    foreach {value limit} [list $stream 1 $sequence 0xffffffff $pts 0xffffffffffffffff \
        $dts 0xffffffffffffffff $random 1] {
        if {![string is entier -strict $value] || $value < 0 || $value > $limit} {error "Invalid descriptor argument $value"}
    }
    set size [file size $input]
    if {$size <= 0 || $size > $max_packet || ![file isfile $input]} {error "Invalid packet size $size"}
    if {[file exists $output]} {error "Output already exists: $output"}
    set fd [open $input rb]
    try {set packet [read $fd]} finally {close $fd}
    if {[string length $packet] != $size} {error "Input packet changed or was truncated"}
    set pad [expr {(-$size) & 3}]
    append packet [binary format x$pad]
    binary scan $packet i* words

    set generation [read_reg 1]
    set epoch [read_reg [expr {0x69 + $stream}]]
    if {!([read_reg 0x68] & (1 << (8 + $stream)))} {error "Selected DDR input window is busy or uncalibrated"}
    set base [expr {$stream * 0x40000000}]
    address $base
    set start [clock milliseconds]
    set index 0
    foreach word $words {
        if {[catch {write_reg 0x72 $word} detail options]} {
            puts [format {HAWKEYE_JTAG_UPLOAD_FAILED byte=%d packet_bytes=%d detail=%s} \
                [expr {$index * 4}] $size $detail]
            flush stdout
            if {[catch {
                set address_low [read_reg 0x70]
                set address_high [read_reg 0x71]
                set stream_state [read_reg 0x68]
            } state_detail]} {
                puts "HAWKEYE_JTAG_UPLOAD_STATE_FAILED $state_detail"
            } else {
                puts [format {HAWKEYE_JTAG_UPLOAD_STATE ddr_address=0x%08x%08x streams=0x%08x} \
                    $address_high $address_low $stream_state]
            }
            flush stdout
            return -options $options $detail
        }
        incr index
        if {$upload_watch ne {}} {{*}$upload_watch $index [llength $words]}
        if {$index % 16384 == 0} {puts "UPLOAD bytes=[expr {$index * 4}]/$size"}
    }
    set upload_ms [expr {[clock milliseconds] - $start}]
    set command [descriptor $stream $sequence $pts $dts $random $generation $epoch $size $layout]
    for {set i 0} {$i < 16} {incr i} {
        write_reg [expr {0x20 + 16 * $stream + $i}] [field $command [expr {32 * $i}] 32]
    }
    set begin [clock milliseconds]
    write_reg [expr {0x60 + $stream}] 1
    while {!([read_reg 0x68] & (1 << (4 + $stream)))} {
        if {[clock milliseconds] - $begin >= 10000} {error "No fenced frame completion"}
    }
    set fenced_ms [expr {[clock milliseconds] - $begin}]
    set completion 0
    for {set i 0} {$i < 10} {incr i} {
        set word [read_reg [expr {0x40 + 16 * $stream + $i}]]
        set completion [expr {$completion | ($word << (32 * $i))}]
    }
    if {[field $completion 201 32] != $sequence || [field $completion 233 32] != $epoch ||
        [field $completion 265 32] != $generation || [field $completion 73 64] != $pts ||
        [field $completion 9 64] != $dts || [field $completion 169 32] != $stream + 10} {
        error "Completion tag or timestamps mismatch"
    }
    set status [field $completion 1 8]
    write_reg [expr {0x62 + $stream}] 1
    if {$status} {error [format "Frame completed with status 0x%02x" $status]}
    set encoded [field $completion 137 32]
    set fetch_start [clock milliseconds]
    try {
        if {$encoded <= 0 || $encoded > $output_capacity || $encoded < $prefix} {error "Invalid encoded size $encoded"}
        set read_bytes [expr {$prefix ? $prefix : $encoded}]
        address [expr {$base + $output_offset}]
        set result ""
        for {set i 0} {$i < $read_bytes} {incr i 4} {
            append result [binary format i [read_reg 0x72]]
        }
        set fd [open $output {WRONLY CREAT EXCL}]
        try {
            fconfigure $fd -translation binary
            puts -nonewline $fd [string range $result 0 [expr {$read_bytes - 1}]]
        } finally {close $fd}
    } finally {write_reg [expr {0x64 + $stream}] 1}
    set download_ms [expr {[clock milliseconds] - $fetch_start}]
    if {$prefix} {
        puts "HAWKEYE_JTAG_PREFIX sequence=$sequence encoded_bytes=$encoded captured_bytes=$read_bytes submit_to_fenced_status_ms=$fenced_ms"
        return $encoded
    }
    puts "HAWKEYE_JTAG_FRAME sequence=$sequence bytes=$encoded keyframe=[field $completion 0 1] upload_ms=$upload_ms submit_to_fenced_status_ms=$fenced_ms download_ms=$download_ms"
}

proc hawkeye_jtag::main {arguments} {
    package require ::quartus::jtag
    set cable [hawkeye_cable]
    set devices [get_device_names -hardware_name $cable]
    if {[llength $devices] != 1 || ![string match {*10AX048*} [lindex $devices 0]]} {
        error "HawkEye device not found on $cable"
    }
    open_device -hardware_name $cable -device_name [lindex $devices 0]
    try {
        device_lock -timeout 10000
        try {
            identify
            if {$arguments eq {info}} {
                hawkeye_jtag::info
            } elseif {[llength $arguments] in {8 9} && [lindex $arguments 0] eq "frame"} {
                frame {*}[lrange $arguments 1 end]
            } else {error "Use info or frame STREAM SEQUENCE PTS DTS RANDOM_ACCESS INPUT OUTPUT ?LAYOUT?"}
        } finally {device_unlock}
    } finally {close_device}
}

if {![info exists ::hawkeye_jtag_library]} {
    source [file join [file dirname [info script]] .. .. scripts jtag_cable.tcl]
    hawkeye_jtag::main $argv
}
