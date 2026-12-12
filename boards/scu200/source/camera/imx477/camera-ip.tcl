set def [lindex [get_ipdefs -all -filter {NAME == mipi_csi2_rx_subsystem}] end]
create_ip -vlnv $def -module_name imx477_csi
set ip [get_ips imx477_csi]
set_property XPM_LIBRARIES {XPM_FIFO XPM_MEMORY} [current_project]
set_property -dict {
 CONFIG.SupportLevel 1
 CONFIG.CSI_CONTROLLER_REG_IF false
 CONFIG.CMN_NUM_LANES 2
 CONFIG.CMN_NUM_PIXELS 2
 CONFIG.CMN_PXL_FORMAT RAW12
 CONFIG.C_HS_LINE_RATE 900
 CONFIG.HP_IO_BANK_SELECTION 45
 CONFIG.CLK_LANE_IO_LOC_NAME IO_L1P_T0L_N0_DBC_45
 CONFIG.DATA_LANE0_IO_LOC_NAME IO_L2P_T0L_N2_45
 CONFIG.DATA_LANE1_IO_LOC_NAME IO_L3P_T0L_N4_45
} $ip
if {[get_property CONFIG.DATA_LANE1_IO_LOC $ip] ne "Y29"} {
    error "CSI-2 lane mapping differs from SCU200 J31"
}
generate_target all $ip
create_ip -name v_demosaic -vendor xilinx.com -module_name camera_demosaic
set_property -dict {CONFIG.SAMPLES_PER_CLOCK 2 CONFIG.MAX_DATA_WIDTH 12 CONFIG.MAX_COLS 1920 CONFIG.MAX_ROWS 1080} [get_ips camera_demosaic]
generate_target all [get_ips camera_demosaic]
create_ip -name vio -vendor xilinx.com -library ip -module_name cam_vio
set_property -dict {CONFIG.C_NUM_PROBE_IN 1 CONFIG.C_PROBE_IN0_WIDTH 16 CONFIG.C_NUM_PROBE_OUT 1 CONFIG.C_PROBE_OUT0_WIDTH 8} [get_ips cam_vio]
generate_target all [get_ips cam_vio]
