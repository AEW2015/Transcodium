# Run in the isolated HawkEye Quartus STP session with the bench locks held.
set archive /workspace/hawkeye-native-validation-2de69ca
set sof [file join $archive pcie-native-sg build pcie-native-sg.crXYHJNl output_files hawkeye_pcie_native.sof]
set expected_sha 09e36359a15b78931f86d10afa7df67ea8441f85c68e274f9e423f3d15454c67
set actual_sha [lindex [exec sha256sum -- $sof] 0]
if {$actual_sha ne $expected_sha} {
    error "Native scatter image hash mismatch: $actual_sha"
}

set chain [string map {\r \n} [exec jtagconfig]]
set cables [regexp -all -inline -line {^[[:blank:]]*[[:digit:]]+\)[[:blank:]]+(.+)$} $chain]
set devices [regexp -all -inline -line {^[[:blank:]]+([[:xdigit:]]{8})[[:blank:]]+} $chain]
if {[llength $cables] != 2 || [llength $devices] != 2 ||
    [lindex $cables 1] ne "USB-Blaster \[1-9\]" ||
    [string toupper [lindex $devices 1]] ne "02E240DD"} {
    error "Unexpected isolated HawkEye chain: $chain"
}
set cable [lindex $cables 1]
set ::env(HAWKEYE_JTAG_CABLE) $cable
puts "RESTORE_NATIVE_SRAM_BEGIN $actual_sha $sof"
flush stdout
set report [exec quartus_pgm -m jtag -c $cable -o "p;${sof}@1" 2>@1]
puts $report
if {![string match {*JTAG ID code 0x02E240DD*Configuration succeeded*Successfully performed operation(s)*} $report]} {
    error "Programmer output did not confirm the archived native scatter image"
}
puts "RESTORE_NATIVE_SRAM_CONFIGURED $actual_sha"
flush stdout
source [file join $archive read_native_link.tcl]
puts "RESTORE_NATIVE_SRAM_LINK_PASS"
