# Invoke from an independently staged SU45P stream tree.
set_param general.maxThreads 5
set part xcsu45p-sbvd529-2-i
set stage [pwd]
set device [get_parts $part]
report_property -file part.rpt $device
foreach {item size} {LUT_ELEMENTS 24000 FLIPFLOPS 48000 BLOCK_RAMS 72 DSP 96} {
    if {[get_property $item $device] != $size} {error "Unexpected $part $item"}
}
create_project camera project -part $part
proc camera_config {stage} {
    source -notrace $stage/camera/add_stream.tcl
    foreach ip {imx477_csi cam_vio} {
        report_property -all -file $ip.rpt [get_ips $ip]
    }
    foreach {key val} {
        CSI_BUF_DEPTH 1024 CMN_NUM_LANES 2 CMN_NUM_PIXELS 2 CMN_PXL_FORMAT RAW12
        C_HS_LINE_RATE 900 HP_IO_BANK_SELECTION 27 CLK_LANE_IO_LOC M20
        DATA_LANE0_IO_LOC P22 DATA_LANE1_IO_LOC L21
    } {
        set actual [get_property CONFIG.$key [get_ips imx477_csi]]
        if {$actual ne $val} {error "CSI-2 $key is $actual, expected $val"}
    }
    foreach {key val} {C_NUM_PROBE_IN 1 C_PROBE_IN0_WIDTH 16 C_NUM_PROBE_OUT 1 C_PROBE_OUT0_WIDTH 9} {
        if {[get_property CONFIG.$key [get_ips cam_vio]] ne $val} {error "Unexpected VIO $key"}
    }
    return "CAMERA_CONFIG_OK"
}
puts [camera_config $stage]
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
puts "SU45_IP_OK"
