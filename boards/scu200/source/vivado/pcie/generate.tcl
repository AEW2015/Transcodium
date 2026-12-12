set build [file normalize [lindex $argv 0]]

set ip_dir [file join $build core ip]
file mkdir $ip_dir [file join $build example]
create_project -force pcie_core [file join $build core] -part xcsu200p-sbva1024-2-e

set ipdef [lindex [get_ipdefs -filter {NAME == pcie4ce_uscale_plus}] end]
if {$ipdef eq ""} {error "PCIE4CE is missing from the Vivado IP catalog"}
create_ip -vlnv $ipdef -module_name scu200_pcie -dir $ip_dir
set ip [get_ips scu200_pcie]
set config [dict create \
    CONFIG.PL_LINK_CAP_MAX_LINK_SPEED 16.0_GT/s \
    CONFIG.PL_LINK_CAP_MAX_LINK_WIDTH X4 \
    CONFIG.REF_CLK_FREQ 100_MHz \
    CONFIG.en_gt_selection true \
    CONFIG.select_quad GTH_Quad_221 \
    CONFIG.PL_DISABLE_LANE_REVERSAL true \
    CONFIG.mode_selection Advanced \
    CONFIG.enable_jtag_dbg false \
    CONFIG.AXISTEN_IF_RC_STRADDLE true \
    CONFIG.axisten_if_enable_client_tag false \
    CONFIG.pf0_device_id D004]
if {[info exists ::env(SCU200_PCIE_GEN)] && $::env(SCU200_PCIE_GEN) eq "3"} {
    dict set config CONFIG.PL_LINK_CAP_MAX_LINK_SPEED 8.0_GT/s
    dict set config CONFIG.axisten_if_width 256_bit
    dict set config CONFIG.axisten_freq 125
}
set_property -dict $config $ip
# Advanced mode exposes the additional LTSSM debug logic.
set ltssm [dict create CONFIG.enable_ltssm_dbg false]
set_property -dict $ltssm $ip
dict for {key expected} [dict merge $config $ltssm] {
    set actual [get_property $key $ip]
    puts "READBACK $key $actual"
    if {![string equal -nocase $actual $expected]} {
        error "$key expected $expected, got $actual"
    }
}
puts "ENDPOINT_ID [get_property CONFIG.vendor_id $ip]:[get_property CONFIG.PF0_DEVICE_ID $ip]"
generate_target all $ip
open_example_project -force -dir [file join $build example] $ip
