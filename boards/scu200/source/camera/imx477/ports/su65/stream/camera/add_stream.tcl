# Source this staged script once in a Vivado project for SCU200 Rev B.
# The parent supplies clocks, reset, I/O constraints and the stream sink.
# Keep our camera_source, def and ip variables local to this command.
apply {{camera_source} {
    set project [current_project]
    if {[get_property PART $project] ne "xcsu200p-sbva1024-2-e"} {
        error "The J31 CSI-2 IP setup targets the SCU200 Rev B FPGA"
    }
    foreach name {imx477_csi cam_vio} {
        if {[llength [get_ips -quiet $name]]} {
            error "IP $name already exists in $project"
        }
    }
    set libraries [get_property XPM_LIBRARIES $project]
    source [file join $camera_source camera-ip.tcl]
    set_property XPM_LIBRARIES [lsort -unique [concat $libraries [get_property XPM_LIBRARIES $project]]] $project
    # camera-ip.tcl adds the compact demosaic and RAW12 generator.
    foreach name {imx477_video.v rgb_yuyv.sv imx477_av1_source.sv imx477_stream_ingress.sv
                  imx477_stream_camera.sv imx477_av1_stream.sv} {
        add_files -norecurse [file join $camera_source rtl $name]
    }
    add_files -norecurse [glob -directory [file join [file dirname $camera_source] rtl] *.sv]
}} [file dirname [file normalize [info script]]]
