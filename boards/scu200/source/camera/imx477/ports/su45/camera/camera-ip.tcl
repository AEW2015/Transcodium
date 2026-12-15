set def [lindex [get_ipdefs -all -filter {NAME == mipi_csi2_rx_subsystem}] end]
create_ip -vlnv $def -module_name imx477_csi
set ip [get_ips imx477_csi]
set_property XPM_LIBRARIES {XPM_FIFO XPM_MEMORY XPM_CDC} [current_project]
set_property -dict {
 CONFIG.SupportLevel 1
 CONFIG.CSI_CONTROLLER_REG_IF false
 CONFIG.CSI_BUF_DEPTH 1024
 CONFIG.CMN_NUM_LANES 2
 CONFIG.CMN_NUM_PIXELS 2
 CONFIG.CMN_PXL_FORMAT RAW12
 CONFIG.C_HS_LINE_RATE 900
 CONFIG.HP_IO_BANK_SELECTION 27
 CONFIG.CLK_LANE_IO_LOC_NAME IO_L1P_T0L_N0_DBC_27
 CONFIG.DATA_LANE0_IO_LOC_NAME IO_L2P_T0L_N2_27
 CONFIG.DATA_LANE1_IO_LOC_NAME IO_L3P_T0L_N4_27
} $ip
if {[get_property CONFIG.DATA_LANE1_IO_LOC $ip] ne "L21"} {
    error "CSI-2 lane mapping differs from SU45P SBVD529"
}
generate_target all $ip
add_files [file join $camera_source rtl imx477_compact_demosaic.sv]
set_property verilog_define [concat [get_property verilog_define [get_filesets sources_1]] SCU200_COMPACT_DEMOSAIC] [get_filesets sources_1]
create_ip -name vio -vendor xilinx.com -library ip -module_name cam_vio
set_property -dict {CONFIG.C_NUM_PROBE_IN 1 CONFIG.C_PROBE_IN0_WIDTH 16 CONFIG.C_NUM_PROBE_OUT 1 CONFIG.C_PROBE_OUT0_WIDTH 9} [get_ips cam_vio]
generate_target all [get_ips cam_vio]

add_files [file join $camera_source rtl imx477_pattern.sv]
