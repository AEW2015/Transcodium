set root [file dirname [file normalize [info script]]]
lassign $argv build board_xdc

set project [file join $build example scu200_pcie_ex]
open_project [file join $project scu200_pcie_ex.xpr]

# Preserve the generated hard-IP shell and configuration tie-offs.
set pio [get_files -of_objects [get_filesets sources_1] *pcie_app_uscale.v]
if {[llength $pio] != 1} {error "Expected one generated PIO application"}
set fp [open $pio r]
set app [read $fp]
close $fp
set at [string first "\npio #(" $app]
if {$at < 0} {error "Generated PIO application layout changed"}
set adapter [open [file join $root rtl example_adapter.vh] r]
set integrated [open [file join $build pcie_app_lite.v] w]
puts $integrated [string range $app 0 $at]
puts $integrated [read $adapter]
close $integrated
close $adapter
remove_files $pio
add_files -fileset sources_1 [list [file join $build pcie_app_lite.v] [file join $root rtl lite_dma.sv]]
update_compile_order -fileset sources_1

# Keep the example's timing and configuration constraints. Replace its
# dynamically selected refclk and PERST pins with the board's actual pins.
set generic_xdc [lindex [get_files -of_objects [get_filesets constrs_1] *xilinx_pcie4_uscale_plus_x0y0.xdc] 0]
if {$generic_xdc eq ""} {error "Could not find the generated endpoint example constraints"}
set input [open $generic_xdc r]
set output [open [file join $build example-common.xdc] w]
set replaced 0
while {[gets $input line] >= 0} {
    if {[regexp {^set_property LOC .*\[get_ports (sys_clk_p|sys_clk_n|sys_rst_n)\]} $line]} {
        incr replaced
    } else {
        puts $output $line
    }
}
close $input
close $output
if {$replaced != 3} {error "Expected three generated pin assignments, found $replaced"}
remove_files $generic_xdc
add_files -fileset constrs_1 [list [file join $build example-common.xdc] $board_xdc]

close_project
