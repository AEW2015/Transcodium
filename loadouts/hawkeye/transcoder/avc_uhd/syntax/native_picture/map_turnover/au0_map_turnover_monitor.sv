module au0_map_turnover_monitor (
    input logic clk, rst, begin_slice, end_slice,
    input logic dc_map, ac_map, request_valid, request_ready, response_valid, response_ready,
    input logic cmd_valid, cmd_ready, lookup_valid
);
    int stream;
    int unsigned dc_requests, ac_requests, dc_turnovers, ac_turnovers, direct_issues, context_reads, no_offer_edges;
    wire accept = request_valid && request_ready;
    wire retire = response_valid && response_ready;
    initial begin
        stream = $fopen("map-turnover.log", "w");
        if (stream == 0) $fatal(1, "could not open map-turnover log");
    end
    always @(posedge clk) begin
        if (rst || begin_slice) begin
            dc_requests <= 0;
            ac_requests <= 0;
            dc_turnovers <= 0;
            ac_turnovers <= 0;
            direct_issues <= 0;
            context_reads <= 0;
            no_offer_edges <= 0;
        end else if (end_slice) begin
            $fdisplay(stream, "%0d %0d %0d %0d %0d %0d %0d", dc_requests, ac_requests, dc_turnovers, ac_turnovers,
                      direct_issues, context_reads, no_offer_edges);
        end else if (dc_map || ac_map) begin
            if (accept) begin
                if (dc_map) dc_requests <= dc_requests + 1;
                else ac_requests <= ac_requests + 1;
                if (lookup_valid) context_reads <= context_reads + 1;
                if (retire) begin
                    if (dc_map) dc_turnovers <= dc_turnovers + 1;
                    else ac_turnovers <= ac_turnovers + 1;
                    if (cmd_valid && cmd_ready) direct_issues <= direct_issues + 1;
                end
            end
            if (retire && !accept) no_offer_edges <= no_offer_edges + 1;
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_map_turnover_monitor map_turnover_monitor (
    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .dc_map(entropy.phase == 4'd6 && !entropy.transform_8x8 && entropy.intra16.phase == 3'd0 &&
            entropy.intra16.dc.phase == 3'd1),
    .ac_map(entropy.phase == 4'd6 && !entropy.transform_8x8 && entropy.intra16.phase == 3'd1 &&
            entropy.intra16.ac.state == 3'd2),
    .request_valid(entropy.request_valid), .request_ready(entropy.request_ready),
    .response_valid(entropy.response_valid), .response_ready(entropy.response_ready),
    .cmd_valid(entropy.cmd_valid), .cmd_ready(entropy.cmd_ready), .lookup_valid(entropy.bridge.lookup_valid)
);
