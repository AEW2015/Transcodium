`timescale 1ns/1ps

module avc_uhd_chroma_intra_predict_tb;
    localparam int CASES = 512;
    logic clk = 0, reset = 1;
    logic in_valid = 0, in_ready, out_valid, out_ready = 0, out_last, out_error;
    logic [1:0] mode, top_available, left_available;
    logic corner_available;
    logic [7:0] corner;
    logic [63:0] top_edge, left_edge, pixels;
    logic [2:0] row_index;
    logic [142:0] inputs[CASES];
    logic [512:0] expected[CASES];
    logic [68:0] held_row;
    bit held;
    int sent, completed, row, stalls;
    string input_file, expected_file;

    avc_uhd_chroma_intra_predict dut (.*);
    always #5 clk = ~clk;

    initial begin
        if (!$value$plusargs("INPUTS=%s", input_file) || !$value$plusargs("EXPECTED=%s", expected_file))
            $fatal(1, "chroma prediction vectors are required");
        $readmemh(input_file, inputs);
        $readmemh(expected_file, expected);
        repeat (2) @(negedge clk);
        reset = 0;
        for (int cycle = 0; completed < CASES && cycle < 10000; cycle++) begin
            out_ready = cycle % 11 < 6;
            in_valid = sent < CASES;
            if (in_valid) {mode, top_available, left_available, corner_available, corner, top_edge, left_edge} = inputs[sent];
            @(posedge clk);
            if (held && (!out_valid || held_row !== {out_error, out_last, row_index, pixels}))
                $fatal(1, "chroma prediction changed while stalled");
            held = out_valid && !out_ready;
            held_row = {out_error, out_last, row_index, pixels};
            if (held) stalls++;
            if (in_valid && in_ready) sent++;
            if (out_valid && out_ready) begin
                if (row_index != row || out_error !== expected[completed][512] ||
                    out_last !== (row == 7 || expected[completed][512]) ||
                    pixels !== expected[completed][row*64+:64])
                    $fatal(1, "chroma prediction mismatch at block %0d row %0d", completed, row);
                if (out_last) begin
                    completed++;
                    row = 0;
                end else row++;
            end
            @(negedge clk);
        end
        if (sent != CASES || completed != CASES || out_valid || stalls == 0)
            $fatal(1, "prediction test did not complete or exercise stalls");
        $display("TEST_PASS avc_uhd_chroma_intra_predict blocks=%0d stalls=%0d", completed, stalls);
        $finish;
    end
endmodule
