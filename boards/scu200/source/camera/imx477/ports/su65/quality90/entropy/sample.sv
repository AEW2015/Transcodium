`timescale 1ns/1ps
// File format is one signed 18-bit level per line, in 16 Y, 8 Cb and 8
// Cr raster rows per block. Each frame contains a leading set of complete
// superblocks in the fixed encoder's coded order.
module sample;
    logic clk = 0, reset = 1, start_valid = 0, block_valid = 0;
    logic keyframe = 0, row_valid = 0, finish = 0;
    logic [10:0] block_x, block_y;
    logic [287:0] row_levels;
    logic [17:0] read_address = 0;
    wire start_ready, block_ready, row_ready, block_done, finish_ready, done, error;
    wire [1:0] plane;
    wire [7:0] read_data;
    wire [18:0] size;
    always #5 clk = !clk;
    av1_fixed_tile #(.TILE_WIDTH(1920),.CDF_FILE("fixed-cdfs.hex"),.BYTE_ADDRESS_WIDTH(18),
        .NO_FLUSH_FAST_PATH(1),.RETIRE_NO_FLUSH_AT_COMMIT(1),.REUSE_BASE_SIGN_RECORD(1)) dut (.*);

    integer cycles = 0, symbols = 0, stalls = 0;
`ifdef VERIFY_COMMAND_FIFO
    integer blocked = 0;
    logic held = 0;
    logic [18:0] held_command;
    wire [6:0] occupied = dut.entropy.wr - dut.entropy.rd;
    always @(posedge clk) begin
        if (!reset && dut.entropy.enabled) begin
            if (^occupied === 1'bx || occupied > 64) $fatal(1,"invalid FIFO occupancy");
            if ((occupied == 0) != dut.entropy.empty || (occupied == 64) != dut.entropy.full)
                $fatal(1,"FIFO flags");
            if (held && (!dut.entropy.issue || dut.entropy.command !== held_command))
                $fatal(1,"command changed under backpressure");
            if (finish_ready && (occupied != 0 || dut.entropy.offer))
                $fatal(1,"premature finish");
            if (dut.entropy.full && dut.entropy.offer) blocked <= blocked + 1;
        end
        held <= !reset && dut.entropy.issue && !dut.entropy.lane_ready;
        held_command <= dut.entropy.command;
    end
`endif
    integer stream, levels, frame, id, p, r, c, v, n, first_cycle, first_symbol, i;
    integer frames, blocks;
    string path;
    always @(posedge clk) begin
        cycles <= cycles + 1;
        if (error === 1 || cycles > 20000000) $fatal(1,"tile error or timeout");
        if (dut.entropy.lane.cdf_valid && !dut.entropy.lane.writer_ready) stalls <= stalls+1;
        if (dut.entropy.lane.in_valid && dut.entropy.lane.in_ready)
            $fdisplay(stream,"I %h %h %h",dut.entropy.lane.in_address,
                      dut.entropy.lane.in_symbol,dut.entropy.lane.in_max_symbol);
        if (dut.entropy.lane.cdf_valid && dut.entropy.lane.writer_ready) begin
            if (^{dut.entropy.lane.fl,dut.entropy.lane.fh} === 1'bx)
                $fatal(1,"unknown CDF bound at symbol %0d",symbols);
            $fdisplay(stream,"B %h %h",dut.entropy.lane.fl,dut.entropy.lane.fh);
            symbols <= symbols + 1;
        end
    end

    initial begin
        if (!$value$plusargs("levels=%s",path)) $fatal(1,"Pass +levels=FILE");
        if (!$value$plusargs("blocks=%d",blocks)) blocks = 256;
        if (!$value$plusargs("frames=%d",frames)) frames = 3;
        if (frames < 1 || blocks < 1 || blocks > 8160) $fatal(1,"invalid input geometry");
        stream = $fopen("sample.trace","w");
        levels = $fopen(path,"r");
        if (!stream || !levels) $fatal(1,"open");
        repeat (4) @(negedge clk);
        reset = 0;
        for (frame = 0; frame < frames; frame++) begin
            keyframe = frame == 0;
            while (!start_ready) @(negedge clk);
            start_valid = 1;
            @(negedge clk);
            start_valid = 0;
            // Include all coefficient and mode generation, final FIFO drain
            // and tile termination. Exclude per-tile seed loading and readback.
            while (dut.entropy.state != dut.entropy.CODING) @(negedge clk);
            first_cycle = cycles;
            first_symbol = symbols;
            for (id = 0; id < blocks; id++) begin
                while (!block_ready) @(negedge clk);
                block_x = 64*((id/16)%30) + {id[2],id[0],4'd0};
                block_y = 64*(id/480) + {id[3],id[1],4'd0};
                block_valid = 1;
                @(negedge clk);
                block_valid = 0;
                for (p = 0; p < 3; p++) begin
                    n = p == 0 ? 16 : 8;
                    for (r = 0; r < n; r++) begin
                        row_levels = 0;
                        for (c = 0; c < n; c++) begin
                            if ($fscanf(levels,"%d",v) != 1 || v < -131072 || v > 131071)
                                $fatal(1,"invalid coefficient at frame=%0d block=%0d",frame,id);
                            row_levels[18*c+:18] = v[17:0];
                        end
                        row_valid = 1;
                        do @(posedge clk); while (row_ready !== 1);
                        if (plane !== p[1:0]) $fatal(1,"unexpected plane");
                        @(negedge clk);
                        row_valid = 0;
                    end
                end
                while (!block_done) @(negedge clk);
                @(negedge clk);
            end
            while (!finish_ready) @(negedge clk);
            finish = 1;
            @(negedge clk);
            finish = 0;
            while (!done) @(negedge clk);
            if (^size === 1'bx || size == 0) $fatal(1,"empty tile");
            $display("frame=%0d blocks=%0d symbols=%0d bytes=%0d cycles=%0d cycles_per_block=%0.2f",
                frame,blocks,symbols-first_symbol,size,cycles-first_cycle,1.0*(cycles-first_cycle)/blocks);
            for (i = 0; i < size; i++) begin
                read_address = i;
                @(negedge clk);
                if (^read_data === 1'bx) $fatal(1,"unknown byte");
                $fdisplay(stream,"O %h",read_data);
            end
        end
        if ($fscanf(levels,"%d",v) == 1) $fatal(1,"extra coefficients");
        $fclose(stream);
        $fclose(levels);
`ifdef VERIFY_COMMAND_FIFO
        if ($test$plusargs("require_full") && blocked == 0) $fatal(1,"FIFO never blocked a command");
        $display("FULL_FIFO_STALLS %0d",blocked);
`endif
        $display("SAMPLE_PASS symbols=%0d writer_stalls=%0d",symbols,stalls);
        $finish;
    end
endmodule
