`timescale 1ns/1ps

module avc_uhd_dc_transform_tb;
    localparam int CASES = 2048;
    logic clk = 0, reset = 1;
    logic in_valid = 0, in_ready, out_valid, out_ready = 0, out_last, out_error;
    logic chroma;
    logic [5:0] qp;
    logic [7:0] weight;
    logic [255:0] levels;
    logic [3:0] out_index;
    logic signed [15:0] out_dc;
    logic [270:0] inputs[CASES];
    logic [271:0] expected[CASES];
    logic [21:0] held_dc;
    bit held;
    int sent, completed, coefficient, outputs, stalls, cases;
    string input_file, expected_file;

    avc_uhd_dc_transform dut (.*);
    always #5 clk = ~clk;

    initial begin
        if (!$value$plusargs("INPUTS=%s", input_file) || !$value$plusargs("EXPECTED=%s", expected_file))
            $fatal(1, "DC transform vectors are required");
        if (!$value$plusargs("CASES=%d", cases) || cases < 1 || cases > CASES)
            $fatal(1, "invalid DC transform vector count");
        $readmemh(input_file, inputs, 0, cases - 1);
        $readmemh(expected_file, expected, 0, cases - 1);
        repeat (2) @(negedge clk);
        reset = 0;
        for (int cycle = 0; completed < cases && cycle < cases * 30; cycle++) begin
            out_ready = cycle % 13 < 8;
            in_valid = sent < cases;
            if (in_valid) {chroma, qp, weight, levels} = inputs[sent];
            @(posedge clk);
            if (held && (!out_valid || held_dc !== {out_error, out_last, out_index, out_dc}))
                $fatal(1, "DC output changed while stalled");
            held = out_valid && !out_ready;
            held_dc = {out_error, out_last, out_index, out_dc};
            if (held) stalls++;
            if (in_valid && in_ready) sent++;
            if (out_valid && out_ready) begin
                if (out_index != coefficient || out_last !== (coefficient == (inputs[completed][270] ? 3 : 15)) ||
                    {out_error, out_dc} !== expected[completed][coefficient*17+:17])
                    $fatal(1, "DC mismatch at block %0d coefficient %0d", completed, coefficient);
                outputs++;
                if (out_last) begin
                    completed++;
                    coefficient = 0;
                end else coefficient++;
            end
            @(negedge clk);
        end
        if (sent != cases || completed != cases || out_valid || stalls == 0)
            $fatal(1, "DC test did not complete or exercise stalls");
        $display("TEST_PASS avc_uhd_dc_transform blocks=%0d dc_levels=%0d stalls=%0d", completed, outputs, stalls);
        $finish;
    end
endmodule
