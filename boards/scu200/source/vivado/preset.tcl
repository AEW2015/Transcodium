# Recreate and implement the SCU200 MicroBlaze V board-preset design.
lassign $argv board_part
if {$board_part eq ""} {set board_part xilinx.com:scu200_p:part0:1.1}
if {[llength [get_board_parts -quiet $board_part]] != 1} {error "Missing board preset $board_part"}
set template xilinx.com:design:microblaze_v_preset:2.0
if {[llength [get_example_designs -quiet $template]] != 1} {error "Missing example design $template"}

set build [file normalize build]
if {[file exists [file join $build scu200_basic.xpr]]} {
    error "A build already exists. Run from a new work directory to preserve it."
}
file mkdir $build
create_project scu200_basic $build -part xcsu200p-sbva1024-2-e
set_property board_part $board_part [current_project]
set bd microblaze_v_preset
create_bd_design $bd -mode batch
instantiate_example_design -template $template -design $bd \
    -options {Preset.VALUE Real-time_Processor}
current_bd_design $bd
foreach pattern {xilinx.com:ip:microblaze_riscv:* xilinx.com:ip:axi_uartlite:* xilinx.com:ip:axi_gpio:*} {
    if {![llength [get_bd_cells -hier -filter "VLNV =~ $pattern"]]} {
        error "Preset is missing required IP $pattern"
    }
}
if {![llength [get_bd_intf_ports -filter {VLNV =~ *ddr*}]]} {
    error "Preset is missing an external DDR interface"
}
if {[llength [get_bd_intf_ports -quiet led_8bits]] != 1} {error "Preset is missing its user LED interface"}
validate_bd_design
save_bd_design
set bd_file [get_files "${bd}.bd"]
if {![llength [get_files -quiet "${bd}_wrapper.*"]]} {
    add_files -norecurse [make_wrapper -files $bd_file -top]
}
set_property top ${bd}_wrapper [current_fileset]
update_compile_order -fileset sources_1
write_bd_tcl -force [file join $build block-design.tcl]
assign_bd_address -export_to_file [file join $build address-map.csv] -force
set report [open [file join $build design-info.txt] w]
puts $report "Vivado [version -short]"
puts $report "Board $board_part"
foreach cell [get_bd_cells] {puts $report "[get_property NAME $cell] [get_property VLNV $cell]"}
foreach port [get_bd_intf_ports] {puts $report "Interface [get_property NAME $port] [get_property VLNV $port]"}
close $report

close_project
