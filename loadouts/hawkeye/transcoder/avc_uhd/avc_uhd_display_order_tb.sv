`timescale 1ns/1ps

module avc_uhd_display_order_tb;
    localparam int PICTURES = 435;
    localparam int PAYLOAD = 164;

    logic clk = 0, reset = 1;
    logic start_valid = 0, start_ready;
    logic [31:0] start_index = 0;
    logic in_valid = 0, in_ready, rejected;
    logic [31:0] in_index = 0;
    logic [PAYLOAD-1:0] in_payload = 0;
    logic out_valid, out_ready = 0;
    logic [31:0] out_index;
    logic [PAYLOAD-1:0] out_payload;

    logic [PAYLOAD+31:0] inputs [PICTURES];
    logic [PAYLOAD-1:0] expected [PICTURES];
    logic [PAYLOAD+31:0] stall_value;
    logic stalled;
    int offered, retired, cycles, stall_cycles;
    int unsigned random_bits = 32'h047b30ca;
    string vectors, reference;

    always #5 clk = ~clk;
    avc_uhd_display_order #(.PAYLOAD_BITS(PAYLOAD)) dut (.*);

    task automatic offer(input int index, input bit ready_expected, input bit reject_expected);
        @(negedge clk);
        in_valid = 1;
        in_index = index;
        in_payload = PAYLOAD'(index);
        @(posedge clk);
        if (in_ready !== ready_expected) $fatal(1, "unexpected input readiness at %0d", index);
        #1;
        if (rejected !== reject_expected) $fatal(1, "unexpected rejection at %0d", index);
    endtask

    initial begin
        if (!$value$plusargs("INPUTS=%s", vectors) || !$value$plusargs("EXPECTED=%s", reference))
            $fatal(1, "input and expected metadata required");
        $readmemh(vectors, inputs);
        $readmemh(reference, expected);

        repeat (2) @(negedge clk);
        reset = 0;
        offer(2, 1, 0);
        if (out_valid || start_ready) $fatal(1, "missing earlier picture did not block the output");
        offer(2, 1, 1);
        offer(8, 0, 0);
        offer(0, 1, 0);
        offer(1, 1, 0);
        @(negedge clk);
        in_valid = 0;
        out_ready = 1;
        for (int i = 0; i < 3; i++) begin
            @(posedge clk);
            if (!out_valid || out_index != i || out_payload != PAYLOAD'(i))
                $fatal(1, "directed output order failed at %0d", i);
        end
        offer(0, 1, 1);
        @(negedge clk);
        in_valid = 0;
        out_ready = 0;
        start_valid = 1;
        @(posedge clk);
        if (!start_ready) $fatal(1, "empty output window could not restart");
        @(negedge clk);
        start_valid = 0;

        offered = 0;
        retired = 0;
        stall_cycles = 0;
        stalled = 0;
        for (cycles = 0; retired < PICTURES && cycles < 4096; cycles++) begin
            random_bits = {random_bits[30:0], random_bits[31] ^ random_bits[21] ^ random_bits[1] ^ random_bits[0]};
            out_ready = (random_bits[3:0] < 7);
            if (!in_valid && offered < PICTURES && random_bits[5:4] != 0) begin
                in_valid = 1;
                {in_index, in_payload} = inputs[offered];
            end
            @(posedge clk);
            if (stalled && (!out_valid || {out_index, out_payload} !== stall_value))
                $fatal(1, "output changed under backpressure");
            stalled = out_valid && !out_ready;
            stall_value = {out_index, out_payload};
            if (stalled) stall_cycles++;
            if (out_valid && out_ready) begin
                if (out_index != retired || out_payload !== expected[retired])
                    $fatal(1, "Sony timestamp or surface identity mismatch at display picture %0d", retired);
                retired++;
            end
            if (in_valid && in_ready) begin
                offered++;
                @(negedge clk);
                in_valid = 0;
            end else @(negedge clk);
            if (rejected) $fatal(1, "valid camera input rejected at decode picture %0d", offered);
        end
        if (offered != PICTURES || retired != PICTURES || out_valid || !start_ready || stall_cycles == 0)
            $fatal(1, "Sony replay did not retire all input and exercise stalls");
        $display("TEST_PASS avc_uhd_display_order pictures=%0d stall_cycles=%0d", retired, stall_cycles);
        $finish;
    end
endmodule
