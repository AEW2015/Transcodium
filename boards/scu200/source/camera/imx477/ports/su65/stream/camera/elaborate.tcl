# Run the staged script with Vivado in an empty working directory.
# This elaborates the real camera IP and the encoder, without a board shell.
set_param general.maxThreads 3
create_project su65_stream check_project -part xcsu200p-sbva1024-2-e
source [file join [file dirname [file normalize [info script]]] add_stream.tcl]
# Direct RTL elaboration needs the generated IP sources in this compilation.
set_property GENERATE_SYNTH_CHECKPOINT false [get_files {*cam_vio.xci *imx477_csi.xci}]
generate_target all [get_ips {cam_vio imx477_csi}]
set_property top imx477_av1_stream [get_filesets sources_1]
update_compile_order -fileset sources_1
synth_design -rtl -top imx477_av1_stream -part xcsu200p-sbva1024-2-e
puts "SCU200_STREAM_CAMERA_ELABORATION_OK"
