`timescale 1ns/1ps
module check;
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
    integer cycles = 0, symbols = 0, bytes = 0;
    integer stream;
    always @(posedge clk) begin
        cycles <= cycles + 1;
        if (error === 1 || cycles > 2000000) $fatal(1,"tile error or timeout");
        if (dut.entropy.lane.in_valid && dut.entropy.lane.in_ready)
            $fdisplay(stream,"I %h %h %h",dut.entropy.lane.in_address,
                      dut.entropy.lane.in_symbol,dut.entropy.lane.in_max_symbol);
        if (dut.entropy.lane.cdf_valid && dut.entropy.lane.writer_ready) begin
            if ((^dut.entropy.lane.fl === 1'bx) || (^dut.entropy.lane.fh === 1'bx))
                $fatal(1,"unknown CDF bound at symbol %0d",symbols);
            $fdisplay(stream,"B %h %h",dut.entropy.lane.fl,dut.entropy.lane.fh);
            symbols <= symbols + 1;
        end
    end
    logic [31:0] prng = 32'h5699abcd;
    integer frame, block_id, p, r, c, width, last_result;
    initial begin
        stream = $fopen("trace","w");
        repeat (4) @(negedge clk);
        reset = 0;
        for (frame = 0; frame < 2; frame++) begin
            keyframe = frame == 0;
            while (!start_ready) @(negedge clk);
            start_valid = 1;
            @(negedge clk);
            start_valid = 0;
            for (block_id = 0; block_id < 16; block_id++) begin
                while (!block_ready) @(negedge clk);
                block_x = {block_id[2],block_id[0],4'd0};
                block_y = {block_id[3],block_id[1],4'd0};
                block_valid = 1;
                @(negedge clk);
                block_valid = 0;
                for (p = 0; p < 3; p++) begin
                    width = p == 0 ? 16 : 8;
                    for (r = 0; r < width; r++) begin
                        row_levels = 0;
                        for (c = 0; c < width; c++) begin
                            prng = prng ^ (prng << 13);
                            prng = prng ^ (prng >> 17);
                            prng = prng ^ (prng << 5);
                            case (block_id)
                                0: ; // all zero
                                1: if (r+c == 0) row_levels[18*c+:18] = p == 1 ? 18'd15 : -18'd14;
                                2: if (r+c == 2*width-2) row_levels[18*c+:18] = -18'sd131072;
                                3: row_levels[18*c+:18] = prng[17:0];
                                4: if (r == 2 || r == 5) row_levels[18*c+:18] = 18'(c-3);
                                default: if (prng[2:0] < 2) row_levels[18*c+:18] = 18'(prng[12:8]-16);
                            endcase
                        end
                        repeat (prng[1:0]) @(negedge clk);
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
            for (last_result = 0; last_result < size; last_result++) begin
                read_address = last_result;
                @(negedge clk);
                if (^read_data === 1'bx) $fatal(1,"unknown byte");
                $fdisplay(stream,"O %h",read_data);
                bytes = bytes + 1;
            end
            $display("key=%b size=%d cycles=%d symbols=%d",keyframe,size,cycles,symbols);
        end
        $fclose(stream);
        $display("TEST_PASS bytes=%0d symbols=%0d",bytes,symbols);
        $finish;
    end
endmodule
