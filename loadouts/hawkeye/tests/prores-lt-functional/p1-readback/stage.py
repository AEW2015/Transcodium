"""Stage the P1 V6 readback timing experiment and its directed EMIF bench."""

from hashlib import sha256


EXACT_SHA = "8e4474336c7f00c4f8a368137f556acdbd4906d98537ecd5f3f4673c006743a3"
READBACK_SHA = "1fe8e60bd50d55cd1892d93c983bc11a21893495df2bff1b7d9791f86334e120"


def replace(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"expected one source anchor: {old}")
    return source.replace(old, new)


def make_candidate(original):
    if sha256(original).hexdigest() != EXACT_SHA:
        raise ValueError("source differs from the exact P1 V6 fit")
    source = original.decode()
    source = replace(source, "    logic [MEM_WIDTH-1:0] return_data;", """    logic [MEM_WIDTH-1:0] return_data;
    logic verification_arrived;
    logic [MEM_WIDTH-1:0] verification_data;""")
    source = replace(source, "    // Valid AXI writes and verification reads are aligned to 32 bytes.", """    // Classify and carry one ordered verification beat per cycle before
    // updating the pointer. Ordinary AXI returns keep their existing stage.
    if (INTERLEAVE_READS) begin : qualified_readback
        always_ff @(posedge clk or negedge reset_n) begin
            if (!reset_n) verification_arrived <= 0;
            else verification_arrived <= state == READBACK && verify_return;
        end
        always_ff @(posedge clk)
            verification_data <= return_data;
    end else begin : direct_readback
        assign verification_arrived = verify_return;
        assign verification_data = return_data;
    end

    // Valid AXI writes and verification reads are aligned to 32 bytes.""")
    source = replace(source, "assign aligned_read = return_data;", "assign aligned_read = verification_data;")
    source = replace(source, "return_data[511:256] : return_data[255:0]", "verification_data[511:256] : verification_data[255:0]")
    source = replace(source, "256'(return_data >>", "256'(verification_data >>")
    source = replace(source, "verification_pending <= state == READBACK && verify_return && verify_head < verify_tail;",
                     "verification_pending <= state == READBACK && verification_arrived && verify_head < verify_tail;")
    source = replace(source, "if (verify_return && verify_head < verify_tail) begin",
                     "if (verification_arrived && verify_head < verify_tail) begin")
    return source


def make_aw_candidate(original):
    if sha256(original).hexdigest() != READBACK_SHA:
        raise ValueError("source differs from the routed P1 readback stage")
    source = replace(original.decode(), "    logic address_saved, data_saved;",
                     "    logic address_saved, address_match_valid, data_saved;")
    source = replace(source, "    // The command slot preserves acceptance order, including across native stalls.",
                     """    // Stage every comparison after capturing AW. A full, duplicate, or
    // timed-out pool can retire while the accepted address remains parked.
    always_ff @(posedge clk) begin
        for (int slot = 0; slot < DEPTH; slot++) begin
            for (int part = 0; part < 4; part++)
                saved_address_match[slot][part] <= address_pool[slot][part*16 +: 16] == saved_address[part*16 +: 16];
        end
    end

    // The command slot preserves acceptance order, including across native stalls.""")
    source = replace(source, "touches_ddr[slot] && address_saved && (&saved_address_match[slot])",
                     "touches_ddr[slot] && address_saved && address_match_valid && (&saved_address_match[slot])")
    source = replace(source, "            address_saved <= 0;\n            data_saved <= 0;",
                     "            address_saved <= 0;\n            address_match_valid <= 0;\n            data_saved <= 0;")
    source = replace(source, "            if (awvalid && awready) begin",
                     "            address_match_valid <= address_saved;\n            if (awvalid && awready) begin")
    source = replace(source, """                // The pending address owns the COLLECT slot until it is queued.
                // A duplicate waits for the old pool to retire, which clears count.
                for (int slot = 0; slot < DEPTH; slot++) begin
                    for (int part = 0; part < 4; part++)
                        saved_address_match[slot][part] <= address_pool[slot][part*16 +: 16] == awaddr[part*16 +: 16];
                end
""", "")
    return replace(source, "end else if (!flush && address_saved && data_saved) begin",
                   "end else if (!flush && address_saved && address_match_valid && data_saved) begin")


def add_hip_capture_constraints(qsf):
    # Reuse the two receive-register locations measured in the Arria 10
    # common-PR V20-R3 fit. The two sample registers can be placed by Quartus.
    capture_sites = {
        "rx_valid_q": "FF_X11_Y14_N34",
        "rx_eop_q": "FF_X11_Y19_N8",
        "rx_sample[34]": None,
        "rx_sample[71]": None,
    }
    for capture, site in capture_sites.items():
        target = f"-to {{pcie|application|{capture}}}"
        if target in qsf:
            raise ValueError(f"unexpected receive placement in the readback control: {capture}")
        qsf += ("set_instance_assignment -name PERIPHERY_TO_CORE_PLACEMENT_AND_ROUTING_OPTIMIZATION ON "
                f"{target} -entity hawkeye_prores_av1_fit\n")
        if site:
            qsf += f"set_location_assignment {site} {target}\n"
    return qsf


def make_directed(source):
    source = replace(source, "    logic corrupt = 0;", """    logic corrupt = 0;
    logic full_rate = 0;
    int initial_return = 0, return_streak = 0, longest_streak = 0;
    int first_b_cycle = 0, last_return_cycle = 0;""")
    source = replace(source, "    assign amm_ready = cycle % 5 != 2;", "    assign amm_ready = full_rate || cycle % 5 != 2;")
    source = replace(source, "        if (stalled && last_command !== command)", """        if (full_rate && amm_readdatavalid) begin
            return_streak <= return_streak + 1;
            last_return_cycle <= cycle;
            if (return_streak + 1 > longest_streak)
                longest_streak <= return_streak + 1;
        end else begin
            return_streak <= 0;
        end
        if (full_rate && bvalid && first_b_cycle == 0) begin
            if (longest_streak != 8)
                $fatal(1, "B appeared before all eight verification data beats");
            first_b_cycle <= cycle;
        end
        if (stalled && last_command !== command)""")
    source = replace(source, "            amm_readdata <= memory[read_addresses[returned]] ^ (corrupt ? MEM_WIDTH'(1) : '0);",
                     """            if (full_rate && ((returned - initial_return) % 2 != 0))
                amm_readdata <= ~memory[read_addresses[returned]];
            else
                amm_readdata <= memory[read_addresses[returned]] ^ (corrupt ? MEM_WIDTH'(1) : '0);""")
    source = replace(source, '        $display("HAWKEYE_EMIF_BATCH_PASS', """        // Full pool with eight consecutive responses and alternating faults.
        // With 512-bit EMIF this also alternates the lower and upper halves.
        rready = 0;
        measure_mixed = 0;
        initial_return = returned;
        full_rate = 1;
        for (int slot = 0; slot < 8; slot++)
            enqueue(64'(slot * 32), 7'(40 + slot), 32'h2d91_b800 + 32'(slot), '1);
        for (int slot = 0; slot < 8; slot++)
            retire(7'(40 + slot), slot % 2 == 0 ? 2'b00 : 2'b10);
        if (returned - initial_return != 8 || reads != returned || longest_streak != 8 || !idle)
            $fatal(1, "%0d-bit full-rate readback lost credit or data", MEM_WIDTH);
        full_rate = 0;
        $display("READBACK_FULL_RATE width=%0d interleaved=%b consecutive=%0d alternating_errors=4 first_b_after_last_r=%0d",
                 MEM_WIDTH, INTERLEAVED, longest_streak, first_b_cycle - last_return_cycle);
        $display("HAWKEYE_EMIF_BATCH_PASS""")
    return source


def make_aw_directed(source):
    return replace(make_directed(source), '        $display("HAWKEYE_EMIF_BATCH_PASS', """        // Park a same-address AW while its predecessor owns the old pool.
        // Withhold W until the old write completes.
        enqueue(0, 7'd60, 32'h71db_0601, '1);
        awaddr = 0;
        awid = 7'd61;
        awvalid = 1;
        do @(posedge clk); while (!awready);
        @(negedge clk);
        awvalid = 0;
        repeat (12) @(negedge clk);
        retire(7'd60, 2'b00);
        wdata = {8{32'h5ac9_06f1}};
        wstrb = '1;
        wvalid = 1;
        do @(posedge clk); while (!wready);
        @(negedge clk);
        wvalid = 0;
        retire(7'd61, 2'b00);
        if (!idle || memory[0][255:0] !== {8{32'h5ac9_06f1}})
            $fatal(1, "a captured AW failed to survive duplicate retirement");
        $display("AW_MATCH_PARKED_DESCRIPTOR_PASS width=%0d interleaved=%0d", MEM_WIDTH, INTERLEAVED);
        $display("HAWKEYE_EMIF_BATCH_PASS""")
