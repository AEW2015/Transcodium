# Verifies the real Tcl transactions against an in-process virtual JTAG peer.
package provide ::quartus::jtag 1.0
namespace eval mocked {
    variable instruction
    variable result
    variable descriptor 0
    variable cursor 0
    variable uploaded ""
    variable pending 0
    variable lease 0
    variable checks 0
}

proc get_device_names {flag cable} {return [list $::env(MOCK_DEVICE)]}
proc open_device {args} {}
proc close_device {} {}
proc device_lock {args} {}
proc device_unlock {} {}
proc after {args} {}

proc device_virtual_ir_shift {args} {
    set index [lindex $args 1]
    set mocked::instruction($index) [lindex $args 3]
}

proc mocked::csr {index write address data} {
    variable cursor
    variable uploaded
    variable descriptor
    variable pending
    variable lease
    set persona $::env(MOCK_PERSONA)
    set scenario $::env(MOCK_SCENARIO)
    set epoch 5
    if {$index != 2} {
        if {$write} {error "P8 trace tried to write CSR data"}
        switch -- $index,$address {
            21,40 {return 0x50385331}
            22,40 {return 0x50384431}
            23,0 {return 0x50385431}
            23,2 {return 0}
            23,3 {return [expr {$scenario eq "p8-upload-reject" ? 0 : $epoch}]}
            23,4 {return [expr {$scenario eq "p8-upload-reject" ? 0 : 1}]}
            21,41 {
                if {$scenario in {p8-upload-invalid p8-upload-reject} && $cursor >= 8} {return 0x20000002}
                return [expr {min(4, $cursor/4)}]
            }
            21,44 {return [expr {$scenario eq "p8-wrong-schema" ? 0x50384931 : 0x50384631}]}
            21,45 {return [expr {$scenario in {p8-upload-invalid p8-upload-reject} && $cursor >= 8 ? 0xc8000002 : 0}]}
            21,47 {return [expr {$scenario in {p8-upload-invalid p8-upload-reject} && $cursor >= 8 ? 0xf0 : 0}]}
            21,48 {return [expr {$scenario in {p8-upload-invalid p8-upload-reject} && $cursor >= 8 ? 0xf00 : 0}]}
            21,49 {return [expr {$scenario in {p8-upload-invalid p8-upload-reject} && $cursor >= 8 ? 0xdc04447f : 0}]}
            default {return 0}
        }
    }
    if {$write} {
        if {$address >= 32 && $address <= 47} {
            set descriptor [expr {$descriptor | ($data << (32 * ($address - 32)))}]
            return 0
        }
        switch -- $address {
            96 {
                set handle [open $::env(MOCK_EXPECTED_INPUT) rb]
                try {set packet [read $handle]} finally {close $handle}
                if {[string range $uploaded 0 [expr {[string length $packet] - 1}]] ne $packet ||
                    (($descriptor >> 162) & 0xffffffff) != [string length $packet] ||
                    (($descriptor >> 418) & 0xffffffff) != $epoch || ($descriptor >> 450) != 1} {
                    error "Wrong upload or descriptor bytes"
                }
                if {$persona == 10 && ((($descriptor >> 130) & 0xffffffff) != 65536 ||
                    (($descriptor >> 194) & 0xffffffffffffffff) != 0xb40000 ||
                    (($descriptor >> 258) & 0xffffffffffffffff) != 0 ||
                    [string length $uploaded] != 65536 || [string index $uploaded end] ne "\x00")} {
                    error "Persona 10 upload or descriptor window differs"
                }
                set pending 1
            }
            98 {set pending 0; set lease [expr {$scenario ni {frame-error stale p8-upload-invalid}}]}
            100 {
                if {!$lease} {error "Released an unleased output"}
                set lease 0
                puts "MOCK_LEASE_RELEASED"
            }
            112 {set cursor $data}
            113 {if {$data != 0} {error "Selected an unexpected bank"}}
            114 {
                if {$lease || $cursor != [string length $uploaded]} {error "Unexpected upload address"}
                append uploaded [binary format i $data]
                incr cursor 4
            }
            default {error "Unexpected writable CSR $address"}
        }
        return 0
    }
    if {$address >= 64 && $address <= 73} {
        if {!$pending} {error "Read a completion without a recorded fence"}
        set status [expr {$scenario in {frame-error p8-upload-invalid} ? 0x9e : 0}]
        set stream_epoch [expr {$::env(MOCK_SCENARIO) eq "stale" ? $epoch - 1 : $epoch}]
        set bytes [expr {$::env(MOCK_SCENARIO) eq "oversize-output" ? 65537 : ($persona == 8 ? 3149811 : 64)}]
        set keyframe [expr {$::env(MOCK_SCENARIO) ne "bad-keyframe"}]
        set completion [expr {$keyframe | ($status << 1) | ($bytes << 137) | (10 << 169) | ($stream_epoch << 233) | (1 << 265)}]
        return [expr {($completion >> (32 * ($address - 64))) & 0xffffffff}]
    }
    switch -- $address {
        0 {return 0x48534331}
        1 {return 1}
        2 {return $persona}
        3 {return 0x92}
        104 {return [expr {0x101 | ($pending << 4)}]}
        105 {return $epoch}
        112 {return $cursor}
        113 {return 0}
        114 {
            if {$::env(MOCK_SCENARIO) in {oversize-output bad-keyframe}} {error "Read an unqualified output lease"}
            if {!$lease || $cursor < 0xb40000 || $cursor >= 0xb40040} {error "Read outside the output lease"}
            set data [expr {$::env(MOCK_SCENARIO) eq "bad-output" ? 0x11111111 : 0x42424242}]
            incr cursor 4
            return $data
        }
        default {error "Unexpected read-only CSR $address"}
    }
}

proc device_virtual_dr_shift {args} {
    set index [lindex $args 1]
    set width [lindex $args 3]
    set ir $mocked::instruction($index)
    if {$index == 0 && $width == 32} {
        if {$ir == 0} {return 48455043}
        return [expr {$::env(MOCK_SCENARIO) eq "restore-down" ? "00000000" : "00007f0f"}]
    }
    if {$width != 64} {error "Unexpected virtual scan width"}
    if {$index == 2 && $ir == 0} {return 00000000484a4d31}
    if {$ir != 1} {error "Unexpected mailbox instruction"}
    set request [expr "0x[lindex $args end]"]
    if {$request & (1 << 63)} {
        if {$::env(MOCK_SCENARIO) eq "p8-upload-reject" && $index == 2 && $mocked::cursor == 8 &&
            (($request >> 40) & 1) && (($request >> 32) & 255) == 114} {
            set mocked::result($index) 0000000000000006
            return 0000000000000001
        }
        set word [mocked::csr $index [expr {($request >> 40) & 1}] [expr {($request >> 32) & 255}] \
                      [expr {$request & 0xffffffff}]]
        set mocked::result($index) [format %016llx [expr {($word << 32) | 2}]]
        return 0000000000000001
    }
    return $mocked::result($index)
}

set script [lindex $argv 0]
set argv [lrange $argv 1 end]
source $script
