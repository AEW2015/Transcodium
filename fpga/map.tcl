# Standalone CertusPro-NX flow. Run by build.sh in its private output folder.
proc run_tool {args} {
    puts [list {*}$args]
    exec {*}$args >@stdout 2>@stderr
}

proc build {} {
    set root [pwd]
    set radiant $::env(RADIANT_ROOT)
    set tools [file join $radiant bin lin64]
    set inputs [file join $root inputs]
    set part {-a LFCPNX -p LFCPNX-100 -t LFG672 -sp 9_High-Performance_1.0V}
    set implementation [file join $root certuspro-nx impl]
    file mkdir $implementation
    cd $implementation

    set project [open codec.prj w]
    puts $project [list add_file -constraint         [file join $radiant scripts tcl flow radiant_synplify_vars.tcl]]
    puts $project [list add_file -verilog [file join $radiant ip pmi pmi_lfcpnx.v]]
    puts $project [list add_file -vhdl -lib pmi [file join $radiant ip pmi pmi_lfcpnx.vhd]]
    set manifest [open [file join $inputs sources.f] r]
    while {[gets $manifest source] >= 0} {
        puts $project [list add_file -verilog -vlog_std sysv [file join $inputs $source]]
    }
    close $manifest
    puts $project {impl -add impl -type fpga}
    # Keep the same device and RAM inference options as the recorded LFCPNX
    # Synplify build. The physical clock periods are applied in postsyn/map.
    foreach {option value} {
        vlog_std v2001 project_relative_includes 1
        technology LFCPNX part LFCPNX_100 package LFG672I speed_grade -9
        top_module bridge_top_x4 hdl_strict_syntax 0
        frequency 200 srs_instrumentation 1 write_verilog 0
        write_structural_verilog 0 write_vhdl 0 design_rule_fanout_limit 0 seqshift_chain_opt 0
        maxfan 1000 disable_io_insertion 0 retiming 0 pipe 1 infer_seqShift 1
        forcegsr false fix_gated_and_generated_clocks 0 rw_check_on_ram 0
        update_models_cp 0 syn_edif_array_rename 0 Write_declared_clocks_only 1
        seqshift_no_replicate 0 run_design_rule_checker 0 syn_reduce_controlset_size -1
        stop_shift_reset_merging 0 min_cdc_sync_flops 2 unsafe_cdc_netlist_property 0
        const_mult_threshold 3 s44_optimization 0 lattice_software Radiant
        infer_widefn 1 pack_rst_largeram 1 automatic_compile_point 1
        no_sequential_opt 0 symbolic_fsm_compiler 1 compiler_compatible 0
        resource_sharing 1 multi_file_compilation_unit 1 write_apr_constraint 1
    } {
        puts $project [list set_option -$option $value]
    }
    puts $project {project -result_file ./dual_impl.vm}
    puts $project [list set_option log_file [file join $implementation dual_impl.srf]]
    close $project

    run_tool [file join $tools synpwrap] -prj codec.prj
    if {![file exists dual_impl.vm] || [file size dual_impl.vm] == 0} {
        error "Synplify did not produce dual_impl.vm"
    }
    puts "SYNTHESIS_PASS certuspro-nx"
    set ::env(FOUNDRY) [file join $radiant ispfpga]
    set backend [file join $::env(FOUNDRY) bin lin64]
    if {[info exists ::env(LD_LIBRARY_PATH)] && $::env(LD_LIBRARY_PATH) ne ""} {
        set ::env(LD_LIBRARY_PATH) "$backend:$::env(LD_LIBRARY_PATH)"
    } else {
        set ::env(LD_LIBRARY_PATH) $backend
    }
    run_tool [file join $backend postsyn] {*}$part -oc Industrial -top -w -o dual_impl_syn.udb -ldc [file join $inputs clocks.ldc] dual_impl.vm
    if {![file exists dual_impl_syn.udb] || [file size dual_impl_syn.udb] == 0} {
        error "Post-synthesis processing did not produce dual_impl_syn.udb"
    }
    run_tool [file join $backend map] -pdc [file join $inputs bridge.pdc] -i dual_impl_syn.udb -o dual_impl_map.udb -mp dual_impl.mrp -hierrpt
    foreach product {dual_impl_map.udb dual_impl_map.hrr} {
        if {![file exists $product] || [file size $product] == 0} {
            error "Map did not produce $product"
        }
    }
    puts "MAP_PASS certuspro-nx"
}

if {[catch {build} failure]} {
    puts stderr "CertusPro-NX synthesis/map failed: $failure"
    exit 1
}
exit 0
