`timescale 1ns/1ps

module avc_uhd_i16_first_luma_tb;
    logic clk = 0, reset = 1;
    logic in_valid = 0, in_ready, out_valid, out_ready = 0, out_error;
    logic [5:0] qp;
    logic [127:0] weights, pixels, expected, held;
    logic [255:0] dc_levels, ac_levels;
    logic [7:0] input_qp;
    string filename;
    int fixture, rows, count, cycles;

    avc_uhd_i16_first_luma dut (.*);
    assign qp = input_qp[5:0];
    always #5 clk = ~clk;

    initial begin
        if (!$value$plusargs("VECTORS=%s", filename)) $fatal(1, "original luma vectors required");
        fixture = $fopen(filename, "r");
        if (fixture == 0) $fatal(1, "could not open original luma vectors");
        repeat (2) @(negedge clk);
        reset = 0;
        count = $fscanf(fixture, "%h %h %h %h %h", input_qp, weights, dc_levels, ac_levels, expected);
        while (count == 5) begin
            if (input_qp > 51) $fatal(1, "invalid QP in original Sony vector");
            in_valid = 1;
            @(posedge clk);
            if (!in_ready) $fatal(1, "luma pipeline failed to accept a new block");
            @(negedge clk);
            in_valid = 0;
            cycles = 0;
            while (!out_valid && cycles < 80) begin
                @(negedge clk);
                cycles++;
            end
            if (!out_valid || out_error || pixels !== expected)
                $fatal(1, "block %0d differs from stock FFmpeg, expected %x got %x", rows, expected, pixels);
            held = pixels;
            repeat (rows % 4 + 1) begin
                @(negedge clk);
                if (!out_valid || out_error || pixels !== held) $fatal(1, "luma output changed under backpressure");
            end
            out_ready = 1;
            @(negedge clk);
            out_ready = 0;
            rows++;
            count = $fscanf(fixture, "%h %h %h %h %h", input_qp, weights, dc_levels, ac_levels, expected);
        end
        if (rows != 143) $fatal(1, "expected 143 original Sony luma blocks");
        $display("TEST_PASS avc_uhd_i16_first_luma blocks=%0d pixels=%0d", rows, rows * 16);
        $finish;
    end
endmodule
