`timescale 1ns/1ps

module avc_uhd_poc_type0_tb;
    localparam int CASES = 443;
    logic clk = 0, reset = 1;
    logic in_valid = 0, in_ready, in_idr, in_reference;
    logic [4:0] in_lsb;
    logic out_valid, out_ready = 0, out_error;
    logic signed [31:0] out_poc;
    logic [39:0] vectors [CASES];
    logic [32:0] held_result;
    bit held;
    int sent, received, cycles, stalls;
    string input_file;

    always #5 clk = ~clk;
    avc_uhd_poc_type0 dut (.*);

    initial begin
        if (!$value$plusargs("VECTORS=%s", input_file))
            $fatal(1, "POC vectors are required");
        $readmemh(input_file, vectors);
        repeat (2) @(negedge clk);
        reset = 0;
        for (cycles = 0; received < CASES && cycles < 2048; cycles++) begin
            out_ready = cycles % 7 < 4;
            if (sent < CASES) begin
                in_valid = 1;
                {in_idr, in_reference, in_lsb} = vectors[sent][39:33];
            end else in_valid = 0;
            @(posedge clk);
            if (held && (!out_valid || {out_error, out_poc} !== held_result))
                $fatal(1, "POC output changed while stalled");
            held = out_valid && !out_ready;
            held_result = {out_error, out_poc};
            if (held) stalls++;
            if (in_valid && in_ready) sent++;
            if (out_valid && out_ready) begin
                if ({out_error, out_poc} !== vectors[received][32:0])
                    $fatal(1, "POC mismatch at case %0d, observed %0d, expected %0d",
                           received, out_poc, $signed(vectors[received][31:0]));
                received++;
            end
            @(negedge clk);
        end
        if (sent != CASES || received != CASES || out_valid || stalls == 0)
            $fatal(1, "POC replay did not retire every case and exercise stalls");
        $display("TEST_PASS avc_uhd_poc_type0 cases=%0d pictures=435 stall_cycles=%0d", received, stalls);
        $finish;
    end
endmodule
