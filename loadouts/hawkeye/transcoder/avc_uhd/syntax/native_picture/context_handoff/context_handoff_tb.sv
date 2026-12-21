module context_handoff_tb;
    logic clk, rst, request_valid, request_ready, response_valid, response_ready;
    logic [1:0] request_mode, cmd_mode;
    logic [8:0] request_context, lookup_index, update_index;
    logic response_bin, response_error, lookup_valid, context_valid, context_mps, context_cached, cached_mps;
    logic [5:0] context_state, cached_state, update_state, cmd_state, rsp_state;
    logic update_valid, update_mps, cmd_valid, cmd_ready, cmd_mps;
    logic rsp_valid, rsp_ready, rsp_bin, rsp_context_valid, rsp_error, rsp_mps;

    avc_cabac_residual_context dut (.*);

    task automatic cycle;
        #2 clk = 1;
        #2 clk = 0;
        #1;
    endtask

    task automatic request(input logic [1:0] mode, input logic [8:0] address);
        request_mode = mode;
        request_context = address;
        request_valid = 1;
        #1;
        if (!request_ready || lookup_valid != (mode == 0) || lookup_index != address || cmd_valid)
            $fatal(1, "request or context lookup was not ordered");
        cycle();
        request_valid = 0;
        #1;
        if (request_ready || lookup_valid) $fatal(1, "bridge accepted a second in-flight request");
    endtask

    task automatic expect_command(input logic [1:0] mode, input logic [5:0] state, input logic mps);
        #1;
        if (!cmd_valid || cmd_mode != mode || cmd_state != state || cmd_mps != mps)
            $fatal(1, "wrong captured context at the arithmetic command");
    endtask

    task automatic response(input logic [8:0] address, input logic metadata, input logic error,
                            input logic expected_error, input logic expected_update);
        rsp_valid = 1;
        rsp_bin = 1;
        rsp_context_valid = metadata;
        rsp_error = error;
        rsp_state = 6'd39;
        rsp_mps = 1;
        response_ready = 0;
        #1;
        repeat (2) begin
            if (!response_valid || !response_bin || response_error != expected_error ||
                rsp_ready || update_valid || cmd_valid)
                $fatal(1, "held arithmetic response changed or committed early");
            cycle();
        end
        response_ready = 1;
        #1;
        if (!rsp_ready || update_valid != expected_update || (expected_update &&
            (update_index != address || update_state != 39 || !update_mps)))
            $fatal(1, "context commit did not match the retired response");
        cycle();
        rsp_valid = 0;
        response_ready = 0;
        #1;
        if (!request_ready || update_valid || response_valid) $fatal(1, "response retired more than once");
    endtask

    initial begin
        clk = 0;
        rst = 1;
        request_valid = 0;
        context_valid = 0;
        context_cached = 0;
        cmd_ready = 1;
        rsp_valid = 0;
        response_ready = 0;
        cycle();
        rst = 0;

        // The registered initialized bit alone cannot issue until the ROM validates the index.
        request(0, 9'd107);
        context_cached = 1;
        cached_state = 6'd17;
        cached_mps = 1;
        context_state = 6'd59;
        context_mps = 0;
        #1;
        if (cmd_valid) $fatal(1, "cached command escaped before its context read returned");
        cycle();
        context_valid = 1;
        expect_command(0, 6'd17, 1);
        cycle();
        context_valid = 0;
        context_cached = 0;
        response(9'd107, 1, 0, 0, 1);

        // A stalled warm command keeps its exact payload when the read bus changes.
        request(0, 9'd214);
        context_valid = 1;
        context_cached = 1;
        cached_state = 6'd29;
        cached_mps = 0;
        cmd_ready = 0;
        expect_command(0, 6'd29, 0);
        cycle();
        context_valid = 0;
        context_cached = 0;
        cached_state = 6'd62;
        cached_mps = 1;
        repeat (3) begin
            expect_command(0, 6'd29, 0);
            cycle();
        end
        cmd_ready = 1;
        cycle();
        response(9'd214, 1, 0, 0, 1);

        // Cold initialization stays registered, even with no arithmetic backpressure.
        request(0, 9'd402);
        context_valid = 1;
        context_cached = 0;
        context_state = 6'd44;
        context_mps = 1;
        #1;
        if (cmd_valid) $fatal(1, "cold context initialization entered the fast arithmetic path");
        cycle();
        context_valid = 0;
        context_state = 6'd3;
        context_mps = 0;
        expect_command(0, 6'd44, 1);
        cycle();
        response(9'd402, 0, 0, 1, 0);

        request(1, 9'd0);
        expect_command(1, 6'd0, 0);
        cycle();
        response(9'd0, 0, 0, 0, 0);

        request(0, 9'd277);
        context_valid = 1;
        context_cached = 1;
        cached_state = 6'd7;
        cached_mps = 1;
        expect_command(0, 6'd7, 1);
        cycle();
        context_valid = 0;
        response(9'd277, 1, 1, 1, 0);

        request(0, 9'd85);
        cmd_ready = 0;
        context_valid = 1;
        expect_command(0, 6'd7, 1);
        cycle();
        rst = 1;
        #1;
        if (cmd_valid || request_ready || update_valid) $fatal(1, "reset left a held command active");
        cycle();
        rst = 0;
        #1;
        if (!request_ready || cmd_valid || update_valid || response_valid)
            $fatal(1, "reset failed to discard a pending context");
        $display("CONTEXT_HANDOFF_PASS 2 1 1 2 2 1");
        $finish;
    end
endmodule
