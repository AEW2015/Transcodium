# Reuse the Rev B G30 PCIe protocol and PHY settings.
set_param general.maxThreads 6
set stage [file normalize ../../..]
create_project endpoints project -part xcsu200p-sbva1024-2-e
set_property XPM_LIBRARIES {XPM_CDC XPM_FIFO XPM_MEMORY} [current_project]
set ip_dir [file normalize project/ip]
file mkdir $ip_dir
create_ip -name pcie4ce_uscale_plus -module_name scu200_pcie -dir $ip_dir
set ip [get_ips scu200_pcie]
set config [dict create \
    CONFIG.PL_LINK_CAP_MAX_LINK_SPEED 8.0_GT/s CONFIG.PL_LINK_CAP_MAX_LINK_WIDTH X4 \
    CONFIG.REF_CLK_FREQ 100_MHz CONFIG.en_gt_selection true CONFIG.select_quad GTH_Quad_221 \
    CONFIG.PL_DISABLE_LANE_REVERSAL true CONFIG.mode_selection Advanced \
    CONFIG.enable_jtag_dbg false CONFIG.AXISTEN_IF_RC_STRADDLE true \
    CONFIG.axisten_if_enable_client_tag true CONFIG.PF0_DEV_CAP_FUNCTION_LEVEL_RESET_CAPABLE true \
    CONFIG.axisten_if_width 256_bit CONFIG.axisten_freq 125 CONFIG.pf0_device_id D004]
set_property -dict $config $ip
set_property CONFIG.enable_ltssm_dbg false $ip
dict for {k v} $config {
    set actual [get_property $k $ip]
    if {![string equal -nocase $v $actual]} {error "Unexpected $k = $actual"}
}
source $stage/camera/add_stream.tcl
foreach inst [get_ips] {
    generate_target synthesis $inst
    create_ip_run $inst
}
set runs [get_runs -filter {IS_SYNTHESIS && NAME != synth_1}]
launch_runs -jobs 3 $runs
foreach run $runs {
    wait_on_run $run
    if {[get_property PROGRESS $run] ne "100%"} {error "IP synthesis failed on $run"}
}
close_project
puts "STREAM_IP_OK"
