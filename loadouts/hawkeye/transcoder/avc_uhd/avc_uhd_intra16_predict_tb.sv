`timescale 1ns/1ps

module avc_uhd_intra16_predict_tb;
    localparam int CASES = 1024;
    logic clk = 0, reset = 1;
    logic in_valid = 0, in_ready, out_valid, out_ready = 0, out_last, out_error;
    logic [1:0] mode;
    logic top_available, left_available, corner_available;
    logic [7:0] corner;
    logic [127:0] top_edge, left_edge, pixels;
    logic [3:0] row_index;
    logic [268:0] inputs [CASES];
    logic [2048:0] expected [CASES];
    logic [133:0] held_row;
    bit held;
    int sent, completed, row, stalls, rows;
    string input_file, expected_file;

    avc_uhd_intra16_predict dut (.*);
    always #5 clk = ~clk;

    initial begin
        if (!$value$plusargs("INPUTS=%s", input_file) || !$value$plusargs("EXPECTED=%s", expected_file))
            $fatal(1, "intra prediction vectors are required");
        $readmemh(input_file, inputs);
        $readmemh(expected_file, expected);
        repeat (2) @(negedge clk);
        reset = 0;
        for (int cycle = 0; completed < CASES && cycle < 30000; cycle++) begin
            out_ready = cycle % 13 < 9;
            in_valid = sent < CASES;
            if (in_valid) {mode, top_available, left_available, corner_available, corner, top_edge, left_edge} = inputs[sent];
            @(posedge clk);
            if (held && (!out_valid || held_row !== {out_error, out_last, row_index, pixels}))
                $fatal(1, "prediction changed while stalled");
            held = out_valid && !out_ready;
            held_row = {out_error, out_last, row_index, pixels};
            if (held) stalls++;
            if (in_valid && in_ready) sent++;
            if (out_valid && out_ready) begin
                if (row_index != row || out_error !== expected[completed][2048] ||
                    out_last !== (row == 15 || expected[completed][2048]) ||
                    pixels !== expected[completed][row*128+:128])
                    $fatal(1, "prediction mismatch at block %0d row %0d", completed, row);
                rows++;
                if (out_last) begin
                    completed++;
                    row = 0;
                end else row++;
            end
            @(negedge clk);
        end
        if (sent != CASES || completed != CASES || out_valid || stalls == 0)
            $fatal(1, "prediction test did not complete or exercise stalls");
        $display("TEST_PASS avc_uhd_intra16_predict blocks=%0d rows=%0d stall_cycles=%0d", completed, rows, stalls);
        $finish;
    end
endmodule
