# Run only in the isolated Arria 10 Quartus STP session with both locks held.
set worktree [file normalize [file join [file dirname [info script]] ../..]]
set workspace [file dirname $worktree]
set ::hawkeye_jtag_library 1
set ::si5338_profile_library 1
set ::sfp_status_library 1
source [file join $worktree transcoder shell hawkeye_jtag_replay.tcl]
source [file join $worktree ddr4_probe setup_bank_b_clock.tcl]
source [file join $worktree sfp_fabric_probe read_status.tcl]

namespace eval campaign {
    variable evidence
    variable workspace
    variable clock_sof
    variable clock_sha 5bcee8b239f30b8d31e400e685d33c209ef39a00d6c973b455dcee1b15dc06ce
    variable saved_profile {}
    variable payload_may_be_active 0
}

proc campaign::check_hash {file expected} {
    set actual [lindex [exec sha256sum -- $file] 0]
    if {$actual ne $expected} {error "Artifact hash mismatch: $file"}
    puts "ARTIFACT_SHA256 $actual $file"
}

proc campaign::program {sof phase} {
    variable evidence
    set chain [string map {\r \n} [exec jtagconfig]]
    set cables [regexp -all -inline -line {^[[:blank:]]*[[:digit:]]+\)[[:blank:]]+(.+)$} $chain]
    set ids [regexp -all -inline -line {^[[:blank:]]+([[:xdigit:]]{8})[[:blank:]]+} $chain]
    if {[llength $cables] != 2 || [llength $ids] != 2 ||
        [lindex $cables 1] ne {USB-Blaster [1-9]} || [string toupper [lindex $ids 1]] ne "02E240DD"} {
        error "Unexpected isolated HawkEye chain: $chain"
    }
    set cable [lindex $cables 1]
    set ::env(HAWKEYE_JTAG_CABLE) $cable
    puts "SRAM_PROGRAM_BEGIN $phase $sof"
    flush stdout
    set log [file join $evidence "$phase.program.log"]
    exec quartus_pgm -m jtag -c $cable -o "p;${sof}@1" >$log 2>@1
    set fd [open $log r]
    try {set report [read $fd]} finally {close $fd}
    if {![string match {*JTAG ID code 0x02E240DD*Configuration succeeded*Successfully performed operation(s)*} $report]} {
        error "Programmer output did not confirm SRAM configuration for $phase. See $log"
    }
    puts "SRAM_PROGRAM_PASS $phase"
    flush stdout
}

proc campaign::clock_io {command} {
    set cable [hawkeye_cable]
    set devices [get_device_names -hardware_name $cable]
    if {[llength $devices] != 1 || ![string match {*10AX048*} [lindex $devices 0]]} {
        error "HawkEye device not found on $cable"
    }
    open_device -hardware_name $cable -device_name [lindex $devices 0]
    try {
        device_lock -timeout 10000
        try {{*}$command} finally {device_unlock}
    } finally {close_device}
}

proc campaign::set_clocks {} {
    variable evidence
    variable clock_sof
    variable clock_sha
    variable saved_profile
    check_hash $clock_sof $clock_sha
    program $clock_sof clock-profile
    set saved_profile [clock_io {setup_sfp_clocks {}}]
    set fd [open [file join $evidence original-clock-profile.tcldict] {WRONLY CREAT EXCL}]
    try {puts $fd $saved_profile} finally {close $fd}
}

proc campaign::restore_clocks {} {
    variable clock_sof
    variable saved_profile
    if {[dict size $saved_profile]} {
        program $clock_sof clock-restore
        clock_io [list restore_si5338_profile $saved_profile]
    }
}

proc campaign::codec_ready {expected_persona} {
    hawkeye_jtag::identify
    set deadline [expr {[clock milliseconds] + 30000}]
    while {1} {
        set status [hawkeye_jtag::read_reg 0x68]
        if {($status & 0x101) == 0x101} {break}
        if {[clock milliseconds] >= $deadline} {
            error [format "Codec and Bank A DDR did not become ready: stream status 0x%08x" $status]
        }
        after 150
    }
    set generation [hawkeye_jtag::read_reg 1]
    set persona [hawkeye_jtag::read_reg 2]
    if {$generation != 1 || $persona != $expected_persona} {
        error "Expected persona $expected_persona at generation 1, observed persona $persona and generation $generation"
    }
    hawkeye_jtag::info
}

proc campaign::await_transport {transport} {
    variable evidence
    variable payload_may_be_active
    if {$transport in {payload duplex}} {set payload_may_be_active 1}
    set answer [file join $evidence transport-result.txt]
    close [open [file join $evidence codec-ready] {WRONLY CREAT EXCL}]
    puts "HAWKEYE_CODEC_READY"
    flush stdout
    set deadline [expr {[clock milliseconds] + ($transport eq "payload" ? 180000 : 1800000)}]
    while {![file exists $answer]} {
        if {[clock milliseconds] >= $deadline} {error "No farm transport decision from the bench launcher"}
        after 100
    }
    set fd [open $answer r]
    try {set outcome [string trim [read $fd]]} finally {close $fd}
    if {$transport in {payload duplex} && $outcome in {payload_pass payload_fail_safe}} {
        set payload_may_be_active 0
    }
    return $outcome
}

proc campaign::replay_jtag {cases {prefix 0} {upload_watch {}}} {
    variable evidence
    hawkeye_jtag::identify
    set sequence 0
    set fd [open $cases r]
    try {
        while {[gets $fd row] >= 0} {
            set fields [split $row \t]
            if {($prefix && [llength $fields] != 9) ||
                (!$prefix && [llength $fields] ni {5 7})} {error "Invalid replay row at $sequence"}
            lassign $fields packet digest pts dts random_access layout suffix prefix_digest expected_bytes
            if {$layout eq ""} {set layout av1; set suffix obu}
            if {$suffix ni {obu h264 hevc}} {error "Unknown replay file extension $suffix"}
            if {$prefix} {
                set output [file join $evidence [format {capture-%d-prefix.%s} $sequence $suffix]]
                set encoded [hawkeye_jtag::frame 0 $sequence $pts $dts $random_access $packet $output $layout 64 $upload_watch]
                if {$encoded != $expected_bytes} {error "Fenced encoded size differs from the oracle"}
                check_hash $output $prefix_digest
                incr sequence
                continue
            }
            set output [file join $evidence [format {capture-%d.%s} $sequence $suffix]]
            hawkeye_jtag::frame 0 $sequence $pts $dts $random_access $packet $output $layout
            check_hash $output $digest
            puts "HAWKEYE_CODEC_JTAG_FRAME_EXACT $sequence"
            flush stdout
            incr sequence
        }
    } finally {close $fd}
    if {$sequence == 0} {error "The JTAG replay contained no pictures"}
    if {$prefix} {
        puts "HAWKEYE_CODEC_JTAG_PREFIX_MATCH"
        return
    }
    puts "HAWKEYE_CODEC_JTAG_EXACT $sequence"
}

proc campaign::test_route {sof hash expected_persona cases {transport auto} {prefix 0}} {
    check_hash $sof $hash
    program $sof codec-base
    if {[catch {run_sfp_test 4} sfp_result]} {
        puts "INTEGRATED_SFP_CHECK_FAILED $sfp_result"
    } else {puts "INTEGRATED_SFP_CHECK_PASSED"}
    set jtag_ready [expr {![catch {clock_io [list campaign::codec_ready $expected_persona]} jtag_status]}]
    if {!$jtag_ready} {puts "CODEC_JTAG_CHECK_FAILED $jtag_status"}
    if {$transport in {payload duplex} && !$jtag_ready} {error "Payload DMA requires verified codec and DDR identity"}
    if {$transport eq "hevc-pio" && !$jtag_ready} {error "HEVC pacing requires verified codec and DDR identity"}
    if {$transport eq "pr-playlist" && !$jtag_ready} {error "PR playback requires verified boot codec and DDR identity"}
    set outcome [await_transport $transport]
    if {$transport in {payload duplex} && $outcome ni {payload_pass payload_fail_safe payload_hold}} {
        error "Invalid payload transport receipt"
    }
    switch -- $outcome {
        farm_pass {puts "HAWKEYE_CODEC_BAR0_EXACT"}
        farm_fail {error "Farm started a BAR0 replay and did not establish an exact result"}
        payload_pass {puts "HAWKEYE_CODEC_PAYLOAD_EXACT"}
        payload_fail_safe {error "Payload DMA retired with a failed functional replay"}
        payload_hold {error "Payload DMA retirement is unverified"}
        jtag {
            if {!$jtag_ready} {error "The codec JTAG mailbox did not become ready: $jtag_status"}
            puts "HAWKEYE_CODEC_JTAG_BEGIN"
            flush stdout
            clock_io [list campaign::replay_jtag $cases $prefix]
        }
        default {error "Invalid transport decision"}
    }
}

proc campaign::test_ingress {sof hash expected_persona cases transport {prefix 0}} {
    variable evidence
    if {$expected_persona != 8 || $transport ni {farm jtag} || ($prefix && $transport ne "jtag")} {
        error "Unexpected ingress diagnostic profile"
    }
    set probe [file join $::worktree build hawkeye-integration hevc-avc-ingress-diagnostics read_ingress.tcl]
    check_hash $probe 96f97ce8fdfbd84a2b6babd79cd3232fbf9e17d4ecce0711b5a58fb9c537d966
    try {
        test_route $sof $hash $expected_persona $cases $transport $prefix
    } finally {
        if {[file exists [file join $evidence codec-ready]]} {
            set ::hawkeye_ingress_library 1
            uplevel #0 [list source $probe]
            clock_io ::hawkeye_diag_dump
            flush stdout
        }
    }
}

proc campaign::p8_probe_write {label offset word} {
    hawkeye_jtag::address $offset
    set rejected [catch {hawkeye_jtag::write_reg 0x72 $word} detail options]
    if {$rejected && $detail ne "HawkEye mailbox rejected register 0x72"} {
        return -options $options $detail
    }
    set cursor [expr {([hawkeye_jtag::read_reg 0x71] << 32) | [hawkeye_jtag::read_reg 0x70]}]
    set streams [hawkeye_jtag::read_reg 0x68]
    puts [format {HAWKEYE_P8_DDR_WORD label=%s offset=%d value=0x%08x rejected=%d cursor=%d streams=0x%08x} \
        $label $offset $word $rejected $cursor $streams]
    flush stdout
    if {$cursor != ($offset + ($rejected ? 0 : 4)) || ($streams & 0x101) != 0x101} {
        error "P8 word probe lost its input aperture or cursor at $label"
    }
}

proc campaign::p8_probe_sequence {} {
    hawkeye_jtag::identify
    # Test the rejected word in an unused line before replaying short sequences.
    p8_probe_write lane2-first 40 0x40010000
    p8_probe_write lane2-zero 72 0x00000000
    p8_probe_write start-code 0 0x01000000
    p8_probe_write aud 4 0x00100146
    p8_probe_write observed-reject 8 0x40010000
    for {set lane 0} {$lane < 8} {incr lane} {
        p8_probe_write "same-word-lane$lane" [expr {96 + 4 * $lane}] 0x40010000
    }
    foreach lane {2 0 1 3 4 5 6 7} {
        p8_probe_write "reordered-lane$lane" [expr {128 + 4 * $lane}] 0xa5a5a5a5
    }
    puts "HAWKEYE_P8_DDR_WORD_PROBE_COMPLETE"
    flush stdout
}

proc campaign::p8_probe {sof hash} {
    if {$hash ni {
        cf6b2cca527cbd9a8a1eb3e86666a29cd91c0e4b036806a00e07e8b8676bdbcf
        9e7889eddc95b9388557a192dc2f9b7a3c8a3d1b496eea089b332035ad02b3e9
    }} {
        error "P8 word probe requires one of the two exact hardware controls"
    }
    check_hash $sof $hash
    program $sof codec-base
    run_sfp_test 4
    clock_io {campaign::codec_ready 8}
    clock_io campaign::p8_probe_sequence
}

proc campaign::p8_watch_upload {words total} {
    if {$total != 487} {error "P8 upload watcher requires exactly 487 write transactions"}
    if {$words > 16 && $words != $total} {return}
    set cursor [expr {([hawkeye_jtag::read_reg 0x71] << 32) | [hawkeye_jtag::read_reg 0x70]}]
    set saved $::hawkeye_jtag::instance
    try {
        set ::hawkeye_jtag::instance 21
        hawkeye_jtag::select 1
        set flags [hawkeye_jtag::read_reg 0x29]
    } finally {
        set ::hawkeye_jtag::instance $saved
        hawkeye_jtag::select 1
    }
    puts [format "P8_FIRST_AU_UPLOAD_WATCH words=%d cursor=%d flags=0x%08x" $words $cursor $flags]
    flush stdout
    if {$cursor != $words * 4} {error "P8 input cursor disagreed with the completed writes"}
}

proc campaign::p8_first_au {sof hash cases watch_upload} {
    set probe [file join $::worktree build hawkeye-integration p8-transport1440-first-au read_p8_first_au.tcl]
    check_hash $probe 35946ecd72b519282bf2820cafcc25c6f9846de89b4d56cee09733da1978a063
    check_hash $sof $hash
    program $sof codec-base
    run_sfp_test 4
    clock_io {campaign::codec_ready 8}
    set watcher {}
    if {$watch_upload} {set watcher campaign::p8_watch_upload}
    try {
        clock_io [list campaign::replay_jtag $cases 1 $watcher]
    } finally {
        set ::p8_first_au_library 1
        uplevel #0 [list source $probe]
        clock_io ::p8_first_au_dump
        flush stdout
    }
}

proc campaign::with_clocks {script} {
    variable workspace
    variable payload_may_be_active
    source [file join $workspace hawkeye-native-validation-2de69ca read_native_link.tcl]
    puts "NATIVE_BASELINE_READY"
    try {
        set_clocks
        {*}$script
    } on error {message options} {
        puts "HAWKEYE_CAMPAIGN_FAILURE $message"
        flush stdout
        return -options $options $message
    } finally {
        if {$payload_may_be_active} {
            puts "HAWKEYE_PAYLOAD_PRESERVE_SRAM_AND_CLOCKS"
        } else {
            try {restore_clocks} finally {
                source [file join $::worktree transcoder bench restore_native_sram.tcl]
            }
        }
    }
}

proc campaign::playlist {table} {
    variable evidence
    set root $evidence
    set failure 0
    set fd [open $table r]
    try {
        while {[gets $fd row] >= 0} {
            set fields [split $row \t]
            if {[llength $fields] != 5} {error "Invalid playlist row"}
            lassign $fields sof hash name persona cases
            set evidence [file join $root $name]
            puts "HAWKEYE_PLAYLIST_BEGIN $name"
            flush stdout
            if {[catch {test_route $sof $hash $persona $cases} result]} {
                puts "HAWKEYE_PLAYLIST_FAILED $name $result"
                set failure 1
            } else {
                puts "HAWKEYE_PLAYLIST_EXACT $name"
            }
            flush stdout
        }
    } finally {
        close $fd
        set evidence $root
    }
    if {$failure} {error "One or more playlist routes failed"}
}

set campaign::workspace $workspace
set campaign::clock_sof [file join $workspace hawkeye-validation-20261206 clock clockchip_probe output_files clockchip_probe.sof]
if {[llength $argv] == 4 && [lindex $argv 0] eq "p8-ddr-words"} {
    lassign $argv _ sof digest campaign::evidence
    campaign::with_clocks [list campaign::p8_probe $sof $digest]
} elseif {[llength $argv] == 5 && [lindex $argv 0] in {p8-first-au p8-first-au-watch}} {
    lassign $argv mode sof digest campaign::evidence cases
    campaign::with_clocks [list campaign::p8_first_au $sof $digest $cases [expr {$mode eq "p8-first-au-watch"}]]
} elseif {[llength $argv] == 3 && [lindex $argv 0] eq "playlist"} {
    lassign $argv _ campaign::evidence table
    campaign::with_clocks [list campaign::playlist $table]
} elseif {[llength $argv] in {5 6}} {
    lassign $argv sof digest campaign::evidence expected_persona cases transport
    campaign::with_clocks [list campaign::test_route $sof $digest $expected_persona $cases $transport]
} elseif {[llength $argv] == 7 && [lindex $argv 6] eq "output-prefix"} {
    lassign $argv sof digest campaign::evidence expected_persona cases transport
    if {$expected_persona ni {8 9} || $transport ne "jtag"} {error "Unexpected output-prefix profile"}
    campaign::with_clocks [list campaign::test_route $sof $digest $expected_persona $cases $transport 1]
} elseif {[llength $argv] == 7 && [lindex $argv 6] in {ingress ingress-prefix}} {
    lassign $argv sof digest campaign::evidence expected_persona cases transport diagnostic
    campaign::with_clocks [list campaign::test_ingress $sof $digest $expected_persona $cases $transport \
        [expr {$diagnostic eq "ingress-prefix"}]]
} else {
    error "Usage: hawkeye_codec_campaign.tcl SOF SHA256 EVIDENCE PERSONA JTAG_REPLAY_TSV ?TRANSPORT? ?ingress|ingress-prefix|output-prefix? or playlist EVIDENCE TABLE"
}
