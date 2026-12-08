package require ::quartus::project
package require ::quartus::sta

if {[llength $quartus(args)] ni {2 3} || [llength $quartus(args)] == 3 &&
    [lindex $quartus(args) 2] ne "verify-response"} {
    error "Usage: quartus_sta -t audit_band_base_c2h.tcl project report_directory ?verify-response?"
}
lassign $quartus(args) project output variant
set output [file normalize $output]
file mkdir $output

# Match against fitted logical names so bracketed generate indices remain literal.
proc named_registers {broad expression} {
    set names {}
    foreach_in_collection node [get_registers -no_duplicates -nowarn $broad] {
        set name [get_node_info -name $node]
        if {[regexp $expression $name]} {lappend names $name}
    }
    # Quartus treats an empty list as the default all-register collection.
    if {![llength $names]} {
        return [get_registers -nowarn {__HAWKEYE_P8_NO_REGISTER_MATCH_CAN_EXIST__}]
    }
    return [get_registers -nowarn $names]
}

proc checked_clock {token period} {
    set clock [get_clocks [list $token]]
    if {[get_collection_size $clock] != 1} {error "Expected one fitted clock $token"}
    foreach_in_collection node $clock {
        set observed [get_clock_info -period $node]
        if {$observed != $period} {error "Expected $period ns for $token, got $observed"}
        puts [join [list P8_OCTET_CLOCK $token $observed] \t]
    }
    return $clock
}

proc inspect_arc {scope launch latch clock corner output table} {
    foreach check {setup hold} {
        set launch_count [get_collection_size $launch]
        set latch_count [get_collection_size $latch]
        set prefix [list $scope $corner $check $launch_count $latch_count]
        if {$launch_count == 0 || $latch_count == 0} {
            puts $table [join [concat $prefix [list missing-endpoint {} {} {} {}]] \t]
            continue
        }
        set options [list -$check -from_clock $clock -to_clock $clock -from $launch -to $latch -npaths 1]
        set paths [get_timing_paths {*}$options]
        if {[get_collection_size $paths] == 0} {
            puts $table [join [concat $prefix [list no-timed-path {} {} {} {}]] \t]
            continue
        }
        set details "$scope-[string map [list { } _] $corner]-$check.rpt"
        foreach_in_collection path $paths {
            set from [get_node_info -name [get_path_info -from $path]]
            set to [get_node_info -name [get_path_info -to $path]]
            set slack [get_path_info -slack $path]
            puts $table [join [concat $prefix [list measured $from $to $slack $details]] \t]
        }
        report_timing {*}$options -detail full_path -file [file join $output $details]
    }
}

project_open -revision hawkeye_prores_av1_fit $project
try {
    create_timing_netlist -snapshot final
    read_sdc
    update_timing_netlist
    set bank_a [checked_clock {ddr|bank_a_emif|bank_b_emif_core_usr_clk} 5.0]
    checked_clock {ddr|bank_b_emif|bank_b_emif_core_usr_clk} 5.0
    set pcie [checked_clock {pcie|endpoint|native_hip|wys~CORE_CLK_OUT} 4.0]
    set codec [checked_clock clk_125m 8.0]

    set source {codec_region|codec|stage|source}
    set reader "$source|reader"
    set pending_data [get_registers -nowarn [list "${reader}|pending_data*"]]
    set pending_control [get_registers -nowarn [list "${reader}|pending_valid*" "${reader}|pending_bottom*" "${reader}|pending_address*"]]
    set pose [get_registers -nowarn [list "${reader}|emit_bank*" "${reader}|sample_index*" "${reader}|second_unit*"]]
    set stripes [list "${reader}|*paired_rows*"]
    set row_mem [named_registers $stripes {\|ram_block[^|]*~reg[0-9]+}]
    set raw_rows [named_registers $stripes {\.rows\[[0-9]+\]\[[0-9]+\]\[[0-9]+\]}]
    set row_byte [named_registers $stripes {\.row_byte\[[0-9]+\]}]
    set row_output [named_registers $stripes {\.row_byte\[[0-9]+\]|\|ram_block[^|]*~reg[0-9]+}]
    set ar_offer [get_registers -nowarn [list "${reader}|offered*" "${reader}|band*"]]
    set ar_address [named_registers [list "${reader}|araddr*"] {\|araddr\[[0-9]+\]}]
    set ar_bases [get_registers -nowarn [list "${reader}|luma_band_base*" "${reader}|chroma_column_base*"]]
    set ar_fifo [get_registers -nowarn {ddr|a_address_buffer|head*}]
    set c2h_terminal [get_registers -nowarn {payload_dma|bulk_download|*terminal_pending*}]
    set band_bases [get_registers -nowarn [list "${reader}|luma_band_base*" "${reader}|chroma_band_base*"]]
    set old_read_owner [named_registers {ddr|a_read_buffer|head*} {\|head\[256\]}]
    set lease_length [get_registers -nowarn {payload_dma|bulk_download|length*}]
    set captured_validation [get_registers -nowarn {payload_dma|bulk_download|download|marker_offset* payload_dma|bulk_download|download|basic_range_ok*}]
    set row_meta [get_registers -nowarn [list "${reader}|row_frame_last*" "${reader}|row_valid*"]]
    set pixels [get_registers -nowarn [list "${source}|pixels|memory_rtl_*|*~reg*"]]
    set fifo_write_control [get_registers -nowarn [list "${source}|pixels|w_bin*" "${source}|pixels|w_gray*"]]

    foreach bank {0 1} {
        set arb($bank) [named_registers {payload_dma|banks*.arbitration|*} \
            [format {^payload_dma\|banks\[%s\]\.arbitration\|} $bank]]
        set read_head($bank) [named_registers {payload_dma|banks*.arbitration|read_head*} \
            [format {^payload_dma\|banks\[%s\]\.arbitration\|read_head} $bank]]
        set upload($bank) [named_registers {payload_dma|bulk_upload|crossing*.port_cdc|*} \
            [format {^payload_dma\|bulk_upload\|crossing\[%s\]\.port_cdc\|} $bank]]
        set download($bank) [named_registers {payload_dma|bulk_download|crossing*.read_cdc|*} \
            [format {^payload_dma\|bulk_download\|crossing\[%s\]\.read_cdc\|} $bank]]
        set c2h_rsp($bank) [named_registers {payload_dma|bulk_download|crossing*.read_cdc|responses|memory_rtl_*|*~reg*} \
            [format {^payload_dma\|bulk_download\|crossing\[%s\]\.read_cdc\|responses\|} $bank]]
    }
    # V5's standalone Bank A top may factor names under its core without changing the FIFO.
    set c2h_payload [get_registers -nowarn {payload_dma|bulk_download|*payload_buffer*}]
    set cabac "${source}|source|core|encode|codec_and_surfaces|codec|decoder|decoder"
    set init_product [get_registers -nowarn [list "${cabac}|split_init_product*"]]
    set init_inputs [get_registers -nowarn [list "${source}|source|core|encode|codec_and_surfaces|codec|*"]]
    set split_context [named_registers [list "${cabac}|contexts*"] {\|contexts\[17\]\[[0-6]\]}]

    set nodes [open [file join $output nodes.tsv] w]
    set inventory [open [file join $output inventory.tsv] w]
    try {
        puts $nodes "group\tregister"
        puts $inventory "group\tcount"
        foreach {name registers} [list pending-data $pending_data pending-control $pending_control pose $pose \
            mixed-width-ram $row_mem raw-row-flops $raw_rows row-byte $row_byte row-output $row_output row-meta $row_meta \
            bank-a-ar-offer $ar_offer bank-a-ar-address $ar_address bank-a-ar-bases $ar_bases \
            bank-a-ar-buffer $ar_fifo pcie-c2h-end-state $c2h_terminal band-bases $band_bases \
            old-read-owner $old_read_owner c2h-lease-length $lease_length c2h-validation $captured_validation \
            codec-pixel-fifo $pixels fifo-write-control $fifo_write_control \
            bank-a-arb $arb(0) bank-a-read-head $read_head(0) bank-a-h2c $upload(0) bank-a-c2h $download(0) \
            bank-a-c2h-responses $c2h_rsp(0) bank-b-arb $arb(1) bank-b-read-head $read_head(1) \
            bank-b-h2c $upload(1) bank-b-c2h $download(1) bank-b-c2h-responses $c2h_rsp(1) \
            pcie-c2h-payload $c2h_payload cabac-init-product $init_product cabac-init-launch $init_inputs \
            cabac-split-context $split_context] {
            puts $inventory [join [list $name [get_collection_size $registers]] \t]
            foreach_in_collection node $registers {
                puts $nodes [join [list $name [get_node_info -name $node]] \t]
            }
        }
    } finally {
        close $nodes
        close $inventory
    }

    set checks [list \
        bank-a-return-owner-to-pending $read_head(0) $pending_data $bank_a \
        bank-a-return-owner-to-pending-control $read_head(0) $pending_control $bank_a \
        bank-a-ar-address-to-buffer $ar_address $ar_fifo $bank_a \
        bank-a-ar-address-feedback $ar_address $ar_address $bank_a \
        bank-a-ar-offer-to-address $ar_offer $ar_address $bank_a \
        bank-a-ar-bases-to-address $ar_bases $ar_address $bank_a \
        bank-a-pending-data-to-ram $pending_data $row_mem $bank_a \
        bank-a-pending-control-to-ram $pending_control $row_mem $bank_a \
        bank-a-position-to-ram $pose $row_mem $bank_a \
        bank-a-ram-to-pixel-fifo $row_output $pixels $bank_a \
        bank-a-meta-to-pixel-fifo $row_meta $pixels $bank_a \
        bank-a-meta-to-fifo-control $row_meta $fifo_write_control $bank_a \
        bank-a-return-owner-to-c2h-fifo $read_head(0) $c2h_rsp(0) $bank_a \
        pcie-c2h-fifo-to-payload $c2h_rsp(0) $c2h_payload $pcie \
        pcie-c2h-fifo-to-terminal $c2h_rsp(0) $c2h_terminal $pcie \
        bank-a-band-base-feedback $band_bases $band_bases $bank_a \
        pcie-c2h-length-to-validation $lease_length $captured_validation $pcie \
        pcie-c2h-validation-to-terminal $captured_validation $c2h_terminal $pcie \
        codec-cabac-launch-to-split-init $init_inputs $init_product $codec \
        codec-cabac-split-init-to-context $init_product $split_context $codec]
    if {$variant eq "verify-response"} {
        set stored_write [get_registers -nowarn {ddr|a_bridge|data_pool*}]
        set verify_expected [get_registers -nowarn {ddr|a_bridge|*verify_pipeline*expected*}]
        set verify_inputs [get_registers -nowarn {ddr|a_bridge|*verify_pipeline*}]
        set mismatch [get_registers -nowarn {ddr|a_bridge|mismatch_groups*}]
        set response_capture [get_registers -nowarn {payload_dma|bulk_download|*download|response_data*}]
        lappend checks bank-a-write-store-to-verify-capture $stored_write $verify_expected $bank_a \
            bank-a-verify-capture-to-mismatch $verify_inputs $mismatch $bank_a \
            pcie-c2h-fifo-to-response $c2h_rsp(0) $response_capture $pcie \
            pcie-c2h-response-to-payload $response_capture $c2h_payload $pcie
    }
    set paths [open [file join $output paths.tsv] w]
    set severed [open [file join $output severed.tsv] w]
    try {
        set header "scope\tcorner\tcheck\tlaunch_count\tlatch_count\tstatus\tsource\ttarget\tslack_ns\treport"
        puts $paths $header
        puts $severed $header
        set corners 0
        foreach_in_collection condition [get_available_operating_conditions] {
            set name [get_operating_conditions_info -display_name $condition]
            set_operating_conditions $condition
            update_timing_netlist
            foreach {arc launch latch clock} $checks {
                inspect_arc $arc $launch $latch $clock $name $output $paths
            }
            inspect_arc residual-old-return-owner-to-band-bases $old_read_owner $band_bases $bank_a $name $output $severed
            inspect_arc residual-old-length-to-terminal $lease_length $c2h_terminal $pcie $name $output $severed
            if {$variant eq "verify-response"} {
                inspect_arc residual-store-to-mismatch $stored_write $mismatch $bank_a $name $output $severed
            }
            incr corners
        }
        if {$corners != 4} {error "Expected four TimeQuest corners, got $corners"}
    } finally {
        close $paths
        close $severed
    }
    report_clocks -file [file join $output clocks.rpt]
    puts "P8_OCTET_AUDIT_COMPLETE corners=$corners"
} finally {
    project_close
}
