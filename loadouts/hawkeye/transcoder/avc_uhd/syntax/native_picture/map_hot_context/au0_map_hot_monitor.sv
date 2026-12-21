module au0_map_hot_monitor (
    input logic clk, rst, begin_slice, end_slice,
    input logic request_valid, request_ready, response_valid, response_ready,
    input logic [1:0] request_mode,
    input logic [8:0] request_index,
    input logic forward_hot, lookup_valid, cmd_valid, cmd_ready, authoritative_valid,
    input logic [6:0] proposed_context, authoritative_context
);
    int stream;
    int unsigned requests[512], hot[512], lookups[512], same_edge_issues[512];
    wire eligible = (request_index >= 105 && request_index <= 133) ||
                    (request_index >= 166 && request_index <= 194);
    initial begin
        stream = $fopen("map-hot-histogram.log", "w");
        if (stream == 0) $fatal(1, "could not open map hot-context histogram");
    end
    always @(posedge clk) begin
        if (rst || begin_slice) begin
            requests <= '{default: 0};
            hot <= '{default: 0};
            lookups <= '{default: 0};
            same_edge_issues <= '{default: 0};
        end else if (end_slice) begin
            for (int index = 0; index < 512; ++index)
                if (requests[index] != 0)
                    $fdisplay(stream, "%0d %0d %0d %0d %0d", index, requests[index], hot[index], lookups[index],
                              same_edge_issues[index]);
        end else if (request_valid && request_ready && request_mode == 0 && eligible) begin
            requests[request_index] <= requests[request_index] + 1;
            if (lookup_valid)
                lookups[request_index] <= lookups[request_index] + 1;
            if (forward_hot) begin
                if (!authoritative_valid || proposed_context != authoritative_context || lookup_valid || !cmd_valid)
                    $fatal(1, "hot context differs from the authoritative bank at %0d", request_index);
                hot[request_index] <= hot[request_index] + 1;
                if (cmd_ready && response_valid && response_ready)
                    same_edge_issues[request_index] <= same_edge_issues[request_index] + 1;
            end
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_map_hot_monitor map_hot_monitor (
    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .request_valid(entropy.request_valid), .request_ready(entropy.request_ready),
    .response_valid(entropy.response_valid), .response_ready(entropy.response_ready), .request_mode(entropy.request_mode),
    .request_index(entropy.request_context), .forward_hot(entropy.bridge.forward_hot), .lookup_valid(entropy.bridge.lookup_valid),
    .cmd_valid(entropy.cmd_valid), .cmd_ready(entropy.cmd_ready), .authoritative_valid(entropy.initialized[entropy.request_context]),
    .proposed_context(entropy.hot_context), .authoritative_context(entropy.context_bank[entropy.request_context])
);
