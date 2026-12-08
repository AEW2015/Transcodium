`timescale 1ns/1ps

module avc_uhd_intra8_reconstruct_tb;
    localparam int CASES = 1024;
    logic clk = 0, reset = 1;
    logic in_valid = 0, in_ready, out_valid, out_ready = 0, out_error;
    logic [3:0] mode;
    logic top_available, top_right_available, left_available, corner_available;
    logic [7:0] corner;
    logic [127:0] top_edge;
    logic [63:0] left_edge;
    logic [1023:0] coefficients;
    logic [511:0] pixels;
    logic [1231:0] inputs[CASES];
    logic [512:0] expected[CASES], held_block;
    bit held;
    int sent, completed, stalls;
    string input_file, expected_file;

    avc_uhd_intra8_reconstruct dut (.*);
    always #5 clk = ~clk;

    initial begin
        if (!$value$plusargs("INPUTS=%s", input_file) || !$value$plusargs("EXPECTED=%s", expected_file))
            $fatal(1, "8×8 reconstruction vectors are required");
        $readmemh(input_file, inputs);
        $readmemh(expected_file, expected);
        repeat (2) @(negedge clk);
        reset = 0;
        for (int cycle = 0; completed < CASES && cycle < 16000; cycle++) begin
            out_ready = cycle % 13 < 7;
            in_valid = sent < CASES;
            if (in_valid)
                {mode, top_available, top_right_available, left_available, corner_available,
                 corner, top_edge, left_edge, coefficients} = inputs[sent];
            @(posedge clk);
            if (held && (!out_valid || held_block !== {out_error, pixels}))
                $fatal(1, "8×8 reconstruction changed while stalled");
            held = out_valid && !out_ready;
            held_block = {out_error, pixels};
            if (held) stalls++;
            if (in_valid && in_ready) sent++;
            if (out_valid && out_ready) begin
                if ({out_error, pixels} !== expected[completed])
                    $fatal(1, "8×8 reconstruction mismatch at block %0d", completed);
                completed++;
            end
            @(negedge clk);
        end
        if (sent != CASES || completed != CASES || out_valid || stalls == 0)
            $fatal(1, "8×8 reconstruction test did not complete or exercise stalls");
        $display("TEST_PASS avc_uhd_intra8_reconstruct blocks=%0d stalls=%0d", completed, stalls);
        $finish;
    end
endmodule
