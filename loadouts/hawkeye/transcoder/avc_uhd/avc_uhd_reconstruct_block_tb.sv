`timescale 1ns/1ps

module avc_uhd_reconstruct_block_tb #(
    parameter int SIZE = 4
);
    localparam int CASES = 4096;
    localparam int PIXELS = SIZE * SIZE;
    logic clk = 0, reset = 1;
    logic in_valid = 0, in_ready, out_valid, out_ready = 0;
    logic [16*PIXELS-1:0] coefficients;
    logic [8*PIXELS-1:0] prediction, reconstructed, held_pixels;
    logic [32*PIXELS-1:0] vectors [CASES];
    bit held;
    int offered, completed, cycles, stalls;
    string input_file;

    avc_uhd_reconstruct_block #(.SIZE(SIZE)) dut (.*);
    always #5 clk = ~clk;

    initial begin
        if (!$value$plusargs("VECTORS=%s", input_file))
            $fatal(1, "reconstruction vectors are required");
        $readmemh(input_file, vectors);
        repeat (2) @(negedge clk);
        reset = 0;
        for (cycles = 0; completed < CASES && cycles < 12000; cycles++) begin
            out_ready = cycles % 13 < 9;
            if (!in_valid && offered < CASES && cycles % 17 != 0) begin
                in_valid = 1;
                {coefficients, prediction} = vectors[offered][32*PIXELS-1:8*PIXELS];
            end
            @(posedge clk);
            if (held && (!out_valid || reconstructed !== held_pixels))
                $fatal(1, "reconstruction changed under backpressure");
            held = out_valid && !out_ready;
            held_pixels = reconstructed;
            if (held) stalls++;
            if (out_valid && out_ready) begin
                if (reconstructed !== vectors[completed][8*PIXELS-1:0])
                    $fatal(1, "reconstruction mismatch at block %0d, size %0d", completed, SIZE);
                completed++;
            end
            if (in_valid && in_ready) begin
                offered++;
                @(negedge clk);
                in_valid = 0;
            end else @(negedge clk);
        end
        if (offered != CASES || completed != CASES || out_valid || stalls == 0)
            $fatal(1, "test did not check every block and exercise backpressure");
        $display("TEST_PASS avc_uhd_reconstruct_block size=%0d blocks=%0d pixels=%0d stalls=%0d",
                 SIZE, completed, completed * PIXELS, stalls);
        $finish;
    end
endmodule
