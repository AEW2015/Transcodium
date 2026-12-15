`timescale 1ns/1ps

// Exercise the staged encoder through real row, queue and result handshakes.
// Only the DDR word endpoint and the writer fault are driven here.
module abort_tb;
`ifdef VERIFY_PERIODIC
    localparam integer HEIGHT = 16;
    integer successes = 0, packet_index = 0;
    wire expected_key = successes % 30 == 0;
`else
    localparam integer HEIGHT = 64;
`endif
    localparam integer BLOCKS = 8*(HEIGHT/16);
    logic clk = 0, reset = 1;
    logic source_valid = 0, response_valid = 0, result_ready = 0, write_idle = 1;
    logic [127:0] source_pixels, reference_pixels;
    wire source_ready, read_valid, response_ready, write_flush;
    wire [63:0] read_address, reference_base;
    wire result_valid, result_good, byte_valid, byte_last, reference_valid;
    integer cycle = 0, dispatched = 0, packets = 0, results = 0;
    integer positive = 0, negative = 0;
    always #5 clk = !clk;
    wire write_ready = cycle % 5 != 0;
    wire byte_ready = cycle % 7 != 0;
    av1_fixed_picture_encoder #(
        .WIDTH(128), .HEIGHT(HEIGHT), .TILE_SPLIT(128), .Y_PITCH(2048), .C_PITCH(1024),
        .SLOT_STRIDE(4194304), .QINDEX(80), .TILE_ADDRESS_WIDTH(18), .PACKED_ROWS(1),
        .NO_FLUSH_FAST_PATH(1), .RETIRE_NO_FLUSH_AT_COMMIT(1), .PREFENCED_SOURCE(1),
        .CDF_FILE("fixed-cdfs.hex")
    ) dut (
        .clk, .reset, .pixel_valid(1'b0), .pixel_plane(2'd0), .pixel_x(11'd0),
        .pixel_y(11'd0), .pixel_data(32'd0), .source_valid, .source_good(1'b1),
        .source_ready, .prepared_source_base(64'h84000000),
        .round_dc(15'd37), .round_ac(15'd43), .quant_dc(15'd885), .quant_ac(15'd753),
        .dequant_dc(15'd74), .dequant_ac(15'd87),
        .read_valid, .read_ready(1'b1), .read_address, .response_valid, .response_ready,
        .response_error(1'b0), .response_word(32'd0),
        .response_source_pixels(source_pixels), .response_reference_pixels(reference_pixels),
        .write_flush, .write_ready, .write_idle, .memory_error(1'b0),
        .reference_valid, .reference_base, .byte_valid, .byte_last, .byte_ready,
        .result_valid, .result_good, .result_ready
    );
    wire [2:0] occupancy = dut.tiles[0].queued.queue.queued;
    logic [287:0] expected_rows [0:127];
    integer enqueued = 0, drained = 0;
    always @(posedge clk) begin
        cycle <= cycle + 1;
        if (cycle > 500000) $fatal(1,"timeout in encoder state %0d",dut.state);
        // Constant 0/255 per block. Opposing reference rows exercise both
        // signs at the largest possible inter residual without modeling DDR.
        response_valid <= read_valid;
        source_pixels <= {128{read_address[4]}};
        reference_pixels <= {128{!read_address[4]}};
        if (response_valid && !response_ready) $fatal(1,"lost DDR response");
        if (dut.block_ready && dut.block_valid) dispatched <= dispatched + 1;
        if (byte_valid && byte_ready && byte_last) packets <= packets + 1;
        if (result_valid && result_ready) results <= results + 1;
`ifdef VERIFY_PERIODIC
        if (!reset) begin
            if (dut.gop_index !== 5'(successes % 30)) $fatal(1,"counter at %0d",successes);
            if (dut.state == dut.START_TILES && dut.key !== expected_key)
                $fatal(1,"wrong key at index %0d",successes);
            if (result_valid && result_ready && result_good) successes <= successes + 1;
            if (byte_valid && byte_ready) begin
                if (dut.byte_keyframe !== expected_key) $fatal(1,"wrong output key");
                if (packet_index == 2) begin
                    // Two-byte temporal delimiter, then sequence OBU on keys.
                    if (dut.byte_data !== (expected_key ? 8'h0a : 8'h32))
                        $fatal(1,"unexpected OBU at index %0d",successes);
                    if (expected_key) $display("KEY index=%0d",successes);
                end
                packet_index <= byte_last ? 0 : packet_index+1;
            end
        end
`endif
        if (!reset && occupancy > 4) $fatal(1,"queue overrun");
        if (dut.tile_reset || (source_valid && source_ready)) begin
            enqueued <= 0;
            drained <= 0;
        end else begin
            if (dut.queue_level_valid && dut.level_ready) begin
                if (enqueued-drained >= 128) $fatal(1,"coefficient ring overflow");
                expected_rows[enqueued%128] <= dut.levels;
                enqueued <= enqueued + 1;
            end
            if (dut.tiles[0].syntax_row_valid && dut.tile_row_ready[0]) begin
                if (drained >= enqueued ||
                    dut.tiles[0].syntax_row !== expected_rows[drained%128])
                    $fatal(1,"coefficient queue mismatch at row %0d",drained);
                drained <= drained + 1;
            end
        end
        if (dut.queue_level_valid && dut.level_ready) begin
            if (^dut.levels === 1'bx || dut.levels[287:126] != 0)
                $fatal(1,"unexpected coefficient row");
            for (integer j = 0; j < 7; j++) begin
                if (dut.levels[j*18+10+:8] !== {8{dut.levels[j*18+9]}})
                    $fatal(1,"queue truncates a non-sign bit");
            end
            if ($signed(dut.levels[17:0]) > 400) positive <= positive + 1;
            if ($signed(dut.levels[17:0]) < -400) negative <= negative + 1;
        end
    end

    task automatic submit;
        if (!source_ready || result_valid) $fatal(1,"source interface not ready");
        source_valid = 1;
        @(negedge clk);
        source_valid = 0;
    endtask

    task automatic acknowledge(input bit expected);
        repeat (5) begin
            if (result_valid !== 1 || result_good !== expected || source_ready)
                $fatal(1,"result changed under backpressure");
            @(negedge clk);
        end
        result_ready = 1;
        @(negedge clk);
        result_ready = 0;
        if (!source_ready || result_valid || dut.state != dut.WAIT_SOURCE)
            $fatal(1,"encoder did not return to source");
    endtask

    task automatic abort_stalled;
        integer blocks_before, elapsed;
        logic ref_before;
        logic [63:0] base_before;
        blocks_before = dispatched;
        ref_before = reference_valid;
        base_before = reference_base;
        // Hold the actual arithmetic writer. The transform continues to
        // commit blocks until the coefficient queue runs out of credits.
        force dut.tiles[0].syntax.entropy.lane.writer.state =
              dut.tiles[0].syntax.entropy.lane.writer.WAIT_RANGE;
        submit();
        while (!(dut.state == dut.START_BLOCK && dut.block_valid && occupancy == 4)) @(negedge clk);
        repeat (9) begin
            if (dut.store.state != dut.store.SELECT || dut.block_valid !== 1 ||
                dut.block_ready !== 0 || dispatched != blocks_before + 4 ||
                enqueued != 128 || byte_valid)
                $fatal(1,"dispatch was not stalled on a full queue");
            @(negedge clk);
        end
        write_idle = 0;
        force dut.tiles[0].syntax.entropy.lane.writer.error = 1'b1;
        @(negedge clk);
        release dut.tiles[0].syntax.entropy.lane.writer.error;
        release dut.tiles[0].syntax.entropy.lane.writer.state;
        if (dut.state != dut.RETIRE || !dut.tile_abort) $fatal(1,"abort not dispatched");
        repeat (5) begin
            if (write_flush !== 1 || result_valid || byte_valid)
                $fatal(1,"late tile error did not enter reconstruction flush");
            @(negedge clk);
        end
        if (occupancy !== 0 || dut.tile_queue_empty !== 2'b11) $fatal(1,"stale queue");
        write_idle = 1;
        elapsed = 0;
        while (!result_valid && elapsed < 12) begin
            @(negedge clk);
            elapsed++;
        end
        if (result_valid !== 1 || result_good !== 0) $fatal(1,"expected rejected result");
        if (dispatched != blocks_before + 4 || reference_valid !== ref_before ||
            reference_base !== base_before) $fatal(1,"abort advanced dispatch or LAST");
        $display("ABORT full queue, rejected result, reference_valid=%b",ref_before);
        acknowledge(0);
    endtask

    task automatic encode;
        integer blocks_before, packets_before;
        logic [63:0] base_before;
        blocks_before = dispatched;
        packets_before = packets;
        base_before = reference_base;
        submit();
        while (!result_valid) @(negedge clk);
        if (enqueued != BLOCKS*32 || drained != BLOCKS*32 ||
            dispatched != blocks_before + BLOCKS || packets != packets_before + 1 ||
            !reference_valid || reference_base == base_before || occupancy !== 0)
            $fatal(1,"incomplete recovery picture");
        acknowledge(1);
`ifndef VERIFY_PERIODIC
        $display("RECOVERY blocks=%0d packets=1",BLOCKS);
`endif
    endtask

    initial begin
        repeat (4) @(negedge clk);
        reset = 0;
        @(negedge clk);
        abort_stalled();
        encode();
        abort_stalled();
        encode();
        if (packets != 2 || results != 4 || positive == 0 || negative == 0)
            $fatal(1,"missing result, packet or extreme level");
`ifdef VERIFY_PERIODIC
        for (integer frame=2; frame<=60; frame++) begin
            if (frame==29 || frame==30 || frame==59 || frame==60) abort_stalled();
            encode();
        end
        if (successes != 61 || packets != 61 || results != 67 || packet_index != 0)
            $fatal(1,"incorrect GOP accounting");
        $display("SU65_PERIODIC_PASS frames=61 failures=6");
`endif
        $display("SU65_QUEUE_ABORT_PASS");
        $finish;
    end
endmodule
