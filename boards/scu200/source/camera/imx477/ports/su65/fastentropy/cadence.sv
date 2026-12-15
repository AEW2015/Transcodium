`timescale 1ns/1ps
// Always-available rows expose entropy latency independently of the transform.
module cadence #(parameter bit FAST = 0, AC = 0);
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
    integer stream, frame, group, id, p, r, n, begin_group, i;
    logic [17:0] dc;
    logic check_row;
    wire accepted = dut.entropy.lane.in_valid && dut.entropy.lane.in_ready;
    wire retired = dut.entropy.lane.cdf_valid && dut.entropy.lane.writer_ready;
    always @(posedge clk) begin
        cycles <= cycles + 1;
        if (error === 1 || cycles > 2000000) $fatal(1,"tile error or timeout");
        if (dut.entropy.lane.cdf_valid && !dut.entropy.lane.writer_ready) stalls <= stalls+1;
        if (accepted) begin
            if (^{dut.entropy.lane.in_address,dut.entropy.lane.in_symbol,dut.entropy.lane.in_max_symbol} === 1'bx)
                $fatal(1,"unknown symbol");
            $fdisplay(stream,"I %h %h %h",dut.entropy.lane.in_address,
                      dut.entropy.lane.in_symbol,dut.entropy.lane.in_max_symbol);
        end
        if (retired) begin
            if (^{dut.entropy.lane.fl,dut.entropy.lane.fh} === 1'bx)
                $fatal(1,"unknown CDF bound at symbol %0d",symbols);
            $fdisplay(stream,"B %h %h",dut.entropy.lane.fl,dut.entropy.lane.fh);
            symbols <= symbols + 1;
        end
    end
    if (FAST) always @(posedge clk) begin
        if (check_row && row_valid && dut.coefficients.row_valid &&
            dut.coefficients.state == dut.coefficients.LOAD && row_ready !== 1)
            $fatal(1,"row containing only column zero did not retire immediately");
    end

    initial begin
        stream = $fopen("cadence.trace","w");
        repeat (4) @(negedge clk);
        reset = 0;
        for (frame = 0; frame < 2; frame++) begin
            keyframe = frame == 0;
            while (!start_ready) @(negedge clk);
            start_valid = 1;
            @(negedge clk);
            start_valid = 0;
            // Exclude seed loading from the block measurements.
            while (dut.entropy.state != dut.entropy.CODING) @(negedge clk);
            for (group = 0; group < 7; group++) begin
                begin_group = cycles;
                for (id = 0; id < 64; id++) begin
                    while (!block_ready) @(negedge clk);
                    block_x = 64*(group*4 + id/16) + {id[2],id[0],4'd0};
                    block_y = {id[3],id[1],4'd0};
                    block_valid = 1;
                    @(negedge clk);
                    block_valid = 0;
                    for (p = 0; p < 3; p++) begin
                        n = p == 0 ? 16 : 8;
                        case (group)
                            0: dc = 0;
                            1: dc = id[0] ? -1 : 1;
                            2: dc = id[0] ? -3 : 3;
                            3: case (id[2:0])
                                0: dc = 18'h20000;
                                1: dc = 18'h1ffff;
                                2: dc = -14;
                                3: dc = 15;
                                4: dc = -16;
                                5: dc = 2;
                                6: dc = -2;
                                default: dc = 255;
                            endcase
                            4: dc = 12;
                            5: dc = id[0] ? -1 : 1;
                            default: dc = id[0] ? 15 : 0;
                        endcase
                        for (r = 0; r < n; r++) begin
                            row_levels = 0;
                            if (r == 0) row_levels[17:0] = dc;
                            // Alternate dense first rows with first-column-only
                            // rows and later AC. This exposes stale RAM data.
                            if (group == 4) begin
                                if (r == 0 && id[0]) row_levels[35:18] = -3;
                                if (r == 1) row_levels[17:0] = -1;
                                if (r == 4) row_levels[71:54] = 2;
                            end
                            if (group == 5) begin
                                if (r == 0) row_levels[35:18] = id[1] ? -1 : 1;
                                if (r == 1) row_levels[17:0] = id[2] ? 1 : -1;
                            end
                            if (group == 6) begin
                                if (r == 0 && id[1]) row_levels[35:18] = id[2] ? -5 : 18'h1ffff;
                                if (r == 1 && id[3]) row_levels[17:0] = id[4] ? 8 : 18'h20000;
                            end
                            check_row = !(|row_levels[287:18]) || (AC && r == 0 && !(|row_levels[287:36]));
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
                $display("key=%b group=%0d blocks=64 cycles=%0d",keyframe,group,cycles-begin_group);
            end
            while (!finish_ready) @(negedge clk);
            finish = 1;
            @(negedge clk);
            finish = 0;
            while (!done) @(negedge clk);
            if (^size === 1'bx || size == 0) $fatal(1,"empty tile");
            for (i = 0; i < size; i++) begin
                read_address = i;
                @(negedge clk);
                if (^read_data === 1'bx) $fatal(1,"unknown byte");
                $fdisplay(stream,"O %h",read_data);
            end
        end
        $fclose(stream);
        if (!stalls) $fatal(1,"writer stalls untested");
        $display("CADENCE_PASS symbols=%0d writer_stalls=%0d",symbols,stalls);
        $finish;
    end
endmodule
