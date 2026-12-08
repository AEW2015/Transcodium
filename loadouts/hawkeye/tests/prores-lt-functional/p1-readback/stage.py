"""Stage the P1 V6 readback timing experiment and its directed EMIF bench."""

from hashlib import sha256


EXACT_SHA = "8e4474336c7f00c4f8a368137f556acdbd4906d98537ecd5f3f4673c006743a3"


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
