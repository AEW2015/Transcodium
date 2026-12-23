# Evaluate Tcl list indexing, buses, loops and conditions. These stand-ins
# only serialize arguments for the static PDC audit. They do not resolve
# timing endpoints or replace checks against a routed device database.
foreach name {get_ports get_nets get_pins get_clocks get_cells ldc_get_groups} {
    proc $name {args} {return [lindex $args end]}
}
foreach name {ldc_set_location ldc_set_port ldc_set_vcc ldc_set_sysconfig
              ldc_set_attribute ldc_create_group set_max_delay set_false_path
              create_clock create_generated_clock set_clock_uncertainty} {
    proc $name {args} {puts [join [list [lindex [info level 0] 0] {*}$args] "\t"]}
}
foreach path $argv {
    puts [join [list source [file tail $path]] "\t"]
    source $path
}
