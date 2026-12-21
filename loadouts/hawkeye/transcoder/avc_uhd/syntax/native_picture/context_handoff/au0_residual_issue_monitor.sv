module au0_residual_issue_monitor (
    input logic clk, rst, begin_slice, end_slice, residual,
    input logic request_valid, request_ready, forward_recent,
    input logic [1:0] request_mode, bridge_phase,
    input logic context_valid, context_cached, cmd_valid, cmd_ready, response_valid, response_ready
);
    int stream;
    int unsigned cycles, worker_no_offer, worker_blocked, requests, decisions, bypasses, direct_recent, direct_issued;
    int unsigned request_only, lookup_cycles, lookup_not_ready, warm_lookups, cold_lookups;
    int unsigned command_issued, command_blocked, response_consumed, response_blocked, response_not_ready, arithmetic_idle;

    initial begin
        stream = $fopen("residual-issue-monitor.log", "w");
        if (stream == 0) $fatal(1, "could not open residual issue monitor");
    end

    always @(posedge clk) begin
        if (rst || begin_slice) begin
            cycles <= 0;
            worker_no_offer <= 0;
            worker_blocked <= 0;
            requests <= 0;
            decisions <= 0;
            bypasses <= 0;
            direct_recent <= 0;
            direct_issued <= 0;
            request_only <= 0;
            lookup_cycles <= 0;
            lookup_not_ready <= 0;
            warm_lookups <= 0;
            cold_lookups <= 0;
            command_issued <= 0;
            command_blocked <= 0;
            response_consumed <= 0;
            response_blocked <= 0;
            response_not_ready <= 0;
            arithmetic_idle <= 0;
        end else if (end_slice) begin
            $fdisplay(stream, "cycles=%0d worker_no_offer=%0d worker_blocked=%0d requests=%0d decisions=%0d bypasses=%0d direct_recent=%0d direct_issued=%0d request_only=%0d lookup_cycles=%0d lookup_not_ready=%0d warm_lookups=%0d cold_lookups=%0d command_issued=%0d command_blocked=%0d response_consumed=%0d response_blocked=%0d response_not_ready=%0d arithmetic_idle=%0d",
                      cycles, worker_no_offer, worker_blocked, requests, decisions, bypasses, direct_recent, direct_issued,
                      request_only, lookup_cycles, lookup_not_ready, warm_lookups, cold_lookups, command_issued,
                      command_blocked, response_consumed, response_blocked, response_not_ready, arithmetic_idle);
        end else if (residual) begin
            cycles <= cycles + 1;
            if (request_valid && !request_ready) worker_blocked <= worker_blocked + 1;
            if (cmd_ready && !cmd_valid) arithmetic_idle <= arithmetic_idle + 1;
            case (bridge_phase)
                2'd0: begin
                    if (!request_valid) worker_no_offer <= worker_no_offer + 1;
                    else if (request_ready) begin
                        requests <= requests + 1;
                        if (request_mode == 0) decisions <= decisions + 1;
                        if (request_mode == 1) bypasses <= bypasses + 1;
                        if (forward_recent) begin
                            direct_recent <= direct_recent + 1;
                            if (cmd_ready && cmd_valid) direct_issued <= direct_issued + 1;
                        end
                        if (!(cmd_ready && cmd_valid)) request_only <= request_only + 1;
                    end
                end
                2'd1: begin
                    lookup_cycles <= lookup_cycles + 1;
                    if (!context_valid) lookup_not_ready <= lookup_not_ready + 1;
                    else if (context_cached) warm_lookups <= warm_lookups + 1;
                    else cold_lookups <= cold_lookups + 1;
                end
                2'd2: begin
                    if (cmd_ready && cmd_valid) command_issued <= command_issued + 1;
                    else command_blocked <= command_blocked + 1;
                end
                2'd3: begin
                    if (!response_valid) response_not_ready <= response_not_ready + 1;
                    else if (!response_ready) response_blocked <= response_blocked + 1;
                    else response_consumed <= response_consumed + 1;
                end
            endcase
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_residual_issue_monitor residual_issue_monitor (
    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .residual(entropy.phase == 4'd6), .request_valid(entropy.request_valid), .request_ready(entropy.request_ready),
    .forward_recent(entropy.bridge.forward_recent), .request_mode(entropy.request_mode), .bridge_phase(entropy.bridge.phase),
    .context_valid(entropy.context_valid), .context_cached(entropy.context_known), .cmd_valid(entropy.cmd_valid),
    .cmd_ready(entropy.cmd_ready), .response_valid(entropy.response_valid), .response_ready(entropy.response_ready)
);
