# Program a volatile PDI using Vivado Hardware Manager.
if {[llength $argv] < 1 || [llength $argv] > 3} {
    error "Usage: program.tcl PDI ?LTX? ?JTAG_HZ?"
}
set pdi [file normalize [lindex $argv 0]]
if {![file isfile $pdi]} {error "Missing PDI $pdi"}
set frequency [expr {[llength $argv] == 3 ? [lindex $argv 2] : 10000000}]
open_hw_manager
connect_hw_server
set cable *
if {[info exists ::env(SCU200_JTAG_CABLE)]} {set cable $::env(SCU200_JTAG_CABLE)}
# The final path component identifies the physical USB cable.
set targets [get_hw_targets -quiet -filter "NAME =~ \"*/xilinx_tcf/Xilinx/$cable\""]
if {[llength $targets] != 1} {error "Expected the local SCU200 JTAG cable. Discovered targets: [get_hw_targets -quiet]"}
set target [lindex $targets 0]
if {[catch {set_property PARAM.FREQUENCY $frequency $target} failure]} {
    catch {puts "SCU200 JTAG frequencies=[list_property_value PARAM.FREQUENCY $target]"}
    error $failure
}
open_hw_target $target
set device [get_hw_devices -quiet xcsu200p*]
if {[llength $device] != 1} {error "Expected one SCU200 device"}
current_hw_device $device
set_property PROGRAM.FILE $pdi $device
if {[llength $argv] >= 2} {
    set_property PROBES.FILE [file normalize [lindex $argv 1]] $device
}
if {[catch {program_hw_devices $device} failure]} {
    catch {refresh_hw_device -update_hw_probes false $device}
    catch {puts "SCU200 PROGRAM.LOG=[get_property PROGRAM.LOG $device]"}
    foreach prop [list_property $device] {
        if {[string match REGISTER.* $prop] && [regexp {(ERROR_STATUS|JTAG_STATUS|PMC_FW_STATUS)$} $prop]} {
            puts "$prop=[get_property $prop $device]"
        }
    }
    error $failure
}
refresh_hw_device $device
set done [get_property {REGISTER.JTAG_STATUS.BIT[34]_DONE} $device]
puts "SCU200 DONE=$done"
puts "SCU200 PMC_STATUS=[get_property {REGISTER.FW_STATUS.BIT[63:32]_PMC_FW_STATUS} $device]"
if {$done ne "1"} {error "SCU200 DONE is not set"}
close_hw_manager
