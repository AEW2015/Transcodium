module au0_level_turnover_monitor (
    input logic clk, rst, begin_slice, end_slice, residual,
    input logic request_valid, request_ready, response_valid, response_ready, response_error,
    input logic cmd_valid, cmd_ready, lookup_valid, forward_updated, update_valid,
    input logic [1:0] request_mode,
    input logic [5:0] cmd_state, rsp_state,
    input logic cmd_mps, rsp_mps
);
    int stream;
    int unsigned cycles, requests, decisions, bypasses, responses, turnovers, issue_turnovers, same_context;
    int unsigned lookup_requests, blocked_requests;
    wire accept = request_valid && request_ready;
    wire retire = response_valid && response_ready;

    initial begin
        stream = $fopen("level-turnover.log", "w");
        if (stream == 0) $fatal(1, "could not open residual turnover log");
    end
    always @(posedge clk) begin
        if (rst || begin_slice) begin
            cycles <= 0;
            requests <= 0;
            decisions <= 0;
            bypasses <= 0;
            responses <= 0;
            turnovers <= 0;
            issue_turnovers <= 0;
            same_context <= 0;
            lookup_requests <= 0;
            blocked_requests <= 0;
        end else if (end_slice) begin
            $fdisplay(stream, "%0d %0d %0d %0d %0d %0d %0d %0d %0d %0d", cycles, requests, decisions, bypasses,
                      responses, turnovers, issue_turnovers, same_context, lookup_requests, blocked_requests);
        end else if (residual) begin
            cycles <= cycles + 1;
            if (accept) begin
                requests <= requests + 1;
                if (request_mode == 0) decisions <= decisions + 1;
                else if (request_mode == 1) bypasses <= bypasses + 1;
                else $fatal(1, "unexpected original residual request mode");
            end
            if (retire) responses <= responses + 1;
            if (accept && retire) begin
                if (response_error) $fatal(1, "accepted lookahead while retiring a failed response");
                turnovers <= turnovers + 1;
                if (cmd_valid && cmd_ready) issue_turnovers <= issue_turnovers + 1;
            end
            if (forward_updated) begin
                if (!retire || !update_valid || lookup_valid || !cmd_valid ||
                    {cmd_state, cmd_mps} != {rsp_state, rsp_mps})
                    $fatal(1, "same-index request failed to use the retiring context update");
                same_context <= same_context + 1;
            end
            if (lookup_valid) lookup_requests <= lookup_requests + 1;
            if (request_valid && !request_ready) blocked_requests <= blocked_requests + 1;
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_level_turnover_monitor level_turnover_monitor (
    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .residual(entropy.phase == 4'd6), .request_valid(entropy.request_valid), .request_ready(entropy.request_ready),
    .request_mode(entropy.request_mode), .response_valid(entropy.response_valid), .response_ready(entropy.response_ready),
    .response_error(entropy.response_error), .cmd_valid(entropy.cmd_valid), .cmd_ready(entropy.cmd_ready),
    .lookup_valid(entropy.bridge.lookup_valid), .forward_updated(entropy.bridge.forward_updated),
    .update_valid(entropy.bridge.update_valid), .cmd_state(entropy.cmd_state), .cmd_mps(entropy.cmd_mps),
    .rsp_state(entropy.rsp_state), .rsp_mps(entropy.rsp_mps)
);
