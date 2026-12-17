`timescale 1ns/1ps
// Re-encode each key block, then feed its libdav1d reconstruction into
// the inter path. Every pixel residual must be zero before the FDCT.
// anchor_test.sv separately exercises the variable-length RAM itself.
module anchor_pixels;
    localparam int BLOCKS = 120 * 68;
    logic clk = 0, reset = 1, start_valid = 0, chroma = 0, inter = 0;
    logic row_valid = 0, level_ready = 1;
    logic [7:0] dc_pixel;
    logic [127:0] pixels;
    logic [359:0] reference_levels;
    wire changed, start_ready, level_valid, result_valid;
    wire [287:0] level_values;
    wire [11:0] bottom_sum, right_sum;
    su65_anchor_worker dut (.*);
    always #2 clk = ~clk;

    // One predictor, 16 raw rows and 16 decoded rows per block.
    logic [127:0] samples [0:BLOCKS*33-1];
    string filename;
    int diagonal = 0, bits = BLOCKS * 24; // eight bits each for DC, Cb and Cr

    function automatic int length(input int level);
        int mag;
        mag = level < 0 ? -level : level;
        // One prefix bit plus twice the magnitude width, or a signed literal.
        return mag == 0 ? 1 : mag == 1 ? 3 : mag < 4 ? 5 :
               mag < 8 ? 7 : mag < 16 ? 9 : mag < 32 ? 11 : 16;
    endfunction

    task automatic transform(input int b, input logic predict);
        int rows, cols, j, rs, bs, code;
        inter = predict;
        start_valid = 1;
        #1;
        if (!start_ready) $fatal(1, "Block %0d start not ready", b);
        @(negedge clk);
        start_valid = 0;
        row_valid = 1;
        rs = 0;
        bs = 0;
        for (int r = 0; r < 16; r++) begin
            pixels = samples[33*b + (predict ? 17 : 1) + r];
            rs += int'(samples[33*b + 17 + r][120+:8]);
            bs += int'(samples[33*b + 32][8*r+:8]);
            @(negedge clk);
        end
        row_valid = 0;
        j = 0;
        rows = 0;
        cols = 0;
        for (int cycle = 0; cycle < 500 && !result_valid; cycle++) begin
            if (predict && dut.f_in && !dut.f_row) begin
                for (int r = 0; r < 16; r++)
                    if (dut.f_data[r] !== 0)
                        $fatal(1, "Nonzero FDCT input at block %0d row %0d col %0d", b, r, cols);
                cols++;
            end
            if (level_valid) begin
                for (int c = 0; c < 16; c++) begin
                    code = int'($signed(level_values[18*c+:18]));
                    if (predict || c + rows >= 8) begin
                        if (code !== 0) $fatal(1, "Unexpected level at block %0d (%0d,%0d)", b, rows, c);
                    end else begin
                        if (c + rows == 7 && code != 0) diagonal++;
                        if (code < -512 || code > 511) $fatal(1, "Level out of range at block %0d", b);
                        reference_levels[10*j+:10] = code[9:0];
                        bits += length(code);
                        j++;
                    end
                end
                rows++;
            end
            @(negedge clk);
        end
        if (!result_valid || rows != 16 || (predict ? cols != 16 : j != 36))
            $fatal(1, "Incomplete transform at block %0d", b);
        if (!predict && (int'(right_sum) != rs || int'(bottom_sum) != bs))
            $fatal(1, "Edge predictor mismatch at block %0d", b);
        @(negedge clk);
    endtask

    initial begin
        if (!$value$plusargs("FILE=%s", filename)) $fatal(1, "Missing input");
        $readmemh(filename, samples);
        repeat (3) @(negedge clk);
        reset = 0;
        for (int b = 0; b < BLOCKS; b++) begin
            dc_pixel = samples[33*b][7:0];
            reference_levels = 0;
            transform(b, 0);
            transform(b, 1);
        end
        if (diagonal == 0) $fatal(1, "Eighth diagonal untested");
        $display("ANCHOR_PIXELS_PASS %0d %0d %0d", BLOCKS*256, diagonal, bits);
        $finish;
    end
endmodule
