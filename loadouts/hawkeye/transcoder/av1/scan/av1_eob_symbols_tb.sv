`timescale 1ns/1ps

module av1_eob_symbols_tb #(parameter int SIZE = 32);
    logic clk = 0, rst = 1;
    logic in_valid = 0, in_ready, in_chroma;
    logic [10:0] in_eob;
    logic symbol_valid, symbol_ready = 0, symbol_chroma, symbol_last;
    logic [1:0] symbol_kind;
    logic [3:0] symbol_value, symbol_alphabet, symbol_context;
    logic [15:0] held, observed, expected;
    int fixture, eob, chroma, events, cases, checked, cycles;
    bit stalled;
    string filename;

    av1_eob_symbols #(.SIZE(SIZE)) dut (.*);
    assign observed = {symbol_kind, symbol_value, symbol_alphabet, symbol_context, symbol_chroma, symbol_last};
    always #5 clk = ~clk;

    always @(posedge clk) begin
        if (!rst) begin
            if (stalled && (!symbol_valid || held !== observed)) $fatal(1, "EOB symbol changed while stalled");
            held = observed;
            stalled = symbol_valid && !symbol_ready;
            if (cycles++ > 85000) $fatal(1, "EOB replay timed out");
        end
    end

    initial begin
        if (!$value$plusargs("VECTORS=%s", filename)) $fatal(1, "EOB fixture required");
        fixture = $fopen(filename, "r");
        if (fixture == 0) $fatal(1, "could not open EOB test fixture");
        repeat (2) @(negedge clk);
        rst = 0;
        while ($fscanf(fixture, "%d %d %d", eob, chroma, events) == 3) begin
            in_eob = 11'(eob);
            in_chroma = 1'(chroma);
            in_valid = 1;
            @(posedge clk);
            if (!in_ready) $fatal(1, "EOB scheduler did not accept a new block");
            @(negedge clk);
            in_valid = 0;
            for (int index = 0; index < events; index++) begin
                if ($fscanf(fixture, "%h", expected) != 1) $fatal(1, "missing expected EOB symbol");
                if ((index + eob) % 3 == 0) repeat (3) @(negedge clk);
                symbol_ready = 1;
                @(posedge clk);
                if (!symbol_valid || (expected[15:14] == 2'd3 ?
                    {symbol_kind, symbol_last} !== 3'b111 : observed !== expected))
                    $fatal(1, "EOB %0d symbol %0d expected %x got %x", eob, index, expected, observed);
                @(negedge clk);
                symbol_ready = 0;
                checked++;
            end
            if (symbol_valid) $fatal(1, "EOB sequence did not end");
            cases++;
        end
        if (cases != (SIZE*SIZE + 2)*2) $fatal(1, "incomplete EOB coverage");
        $display("TEST_PASS eob size=%0d blocks=%0d symbols=%0d", SIZE, cases, checked);
        $finish;
    end
endmodule
