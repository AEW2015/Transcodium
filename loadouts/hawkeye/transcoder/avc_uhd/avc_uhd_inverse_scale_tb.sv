`timescale 1ns/1ps

module avc_uhd_inverse_scale_tb;
    localparam int CASES = 8256;
    logic clk = 0, reset = 1;
    logic in_valid = 0, in_ready, out_valid, out_ready = 0;
    logic size8, dc_prescaled, scale_error;
    logic [2:0] row, column;
    logic [5:0] qp;
    logic [7:0] weight;
    logic signed [15:0] level, scaled;
    logic [54:0] vectors [CASES];
    logic [16:0] held_value;
    bit held;
    int sent, received, stalls;
    string input_file;

    avc_uhd_inverse_scale dut (.*);
    always #5 clk = ~clk;

    initial begin
        if (!$value$plusargs("VECTORS=%s", input_file))
            $fatal(1, "inverse scaling vectors are required");
        $readmemh(input_file, vectors);
        repeat (2) @(negedge clk);
        reset = 0;
        for (int cycle = 0; received < CASES && cycle < 16000; cycle++) begin
            out_ready = cycle % 11 < 7;
            in_valid = sent < CASES;
            if (in_valid) {size8, dc_prescaled, row, column, qp, weight, level} = vectors[sent][54:17];
            @(posedge clk);
            if (held && (!out_valid || {scale_error, scaled} !== held_value))
                $fatal(1, "inverse scaling result changed under backpressure");
            held = out_valid && !out_ready;
            held_value = {scale_error, scaled};
            if (held) stalls++;
            if (in_valid && in_ready) sent++;
            if (out_valid && out_ready) begin
                if ({scale_error, scaled} !== vectors[received][16:0])
                    $fatal(1, "inverse scaling mismatch at coefficient %0d", received);
                received++;
            end
            @(negedge clk);
        end
        if (sent != CASES || received != CASES || out_valid || stalls == 0)
            $fatal(1, "scaling test did not complete or exercise stalls");
        $display("TEST_PASS avc_uhd_inverse_scale coefficients=%0d stall_cycles=%0d", received, stalls);
        $finish;
    end
endmodule
