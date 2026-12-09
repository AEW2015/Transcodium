module au0_cbf_hot_monitor (
    input logic clk, rst, begin_slice, end_slice,
    input logic request, decision, hit, other_hit, initialized, forward_hot, lookup,
    input logic same_edge_update, command_valid, command_ready,
    input logic generic_lookup, other_generic_hit,
    input logic [8:0] request_index, generic_index,
    input logic [6:0] mirror_context, global_context, retiring_context, command_context
);
    wire luma = request_index >= 85 && request_index <= 92;
    wire chroma = request_index >= 97 && request_index <= 104;
    wire eligible = luma || chroma;
    wire generic_cbf = (generic_index >= 85 && generic_index <= 92) ||
                       (generic_index >= 97 && generic_index <= 104);
    wire [2:0] index = chroma ? request_index[2:0] - 3'd1 : request_index[2:0] - 3'd5;
    int stream;
    int unsigned requests[2], hits[2], current_forwards[2], lookups[2], hot[2], issued[2];
    logic [7:0] seen[2];

    initial begin
        stream = $fopen("cbf-hot.log", "w");
        if (stream == 0) $fatal(1, "could not open native CBF mirror log");
    end

    always @(posedge clk) begin
        if (rst || begin_slice) begin
            requests <= '{default: 0};
            hits <= '{default: 0};
            current_forwards <= '{default: 0};
            lookups <= '{default: 0};
            hot <= '{default: 0};
            issued <= '{default: 0};
            seen <= '{default: 0};
        end else if (end_slice) begin
            for (int family = 0; family < 2; ++family)
                $fdisplay(stream, "%0d %0d %0d %0d %0d %0d %0d %0d", family, requests[family], hits[family],
                          current_forwards[family], lookups[family], hot[family], issued[family], $countones(seen[family]));
        end else begin
            if ((hit && (!eligible || other_hit)) || (!hit && mirror_context != 0))
                $fatal(1, "CBF mirror exposed a non-owned or overlapping context");
            if (generic_lookup && generic_cbf && other_generic_hit)
                $fatal(1, "generic CBF read was diverted from the original bank");
            if (request && decision && eligible) begin
                requests[chroma] <= requests[chroma] + 1;
                seen[chroma][index] <= 1;
                if (hit) begin
                    hits[chroma] <= hits[chroma] + 1;
                    if (!initialized || mirror_context != global_context || lookup)
                        $fatal(1, "warm CBF mirror differs from the original bank at %0d", request_index);
                end
                if (same_edge_update) begin
                    current_forwards[chroma] <= current_forwards[chroma] + 1;
                    if (!command_valid || lookup || command_context != retiring_context)
                        $fatal(1, "CBF replacement lost the retiring context at %0d", request_index);
                end else if (lookup) begin
                    lookups[chroma] <= lookups[chroma] + 1;
                    if (initialized) $fatal(1, "a warm CBF request went through the cold lookup at %0d", request_index);
                end
                if (hit && forward_hot) begin
                    hot[chroma] <= hot[chroma] + 1;
                    if (!command_valid || command_context != global_context)
                        $fatal(1, "CBF command did not see the authoritative state at %0d", request_index);
                    if (command_ready) issued[chroma] <= issued[chroma] + 1;
                end
            end
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_cbf_hot_monitor cbf_hot_monitor_inst (
    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .request(entropy.request_valid && entropy.request_ready), .decision(entropy.request_mode == 2'd0),
    .hit(entropy.hot_cbf_hit),
    .other_hit(entropy.hot_map_hit || entropy.hot_level_hit || entropy.hot_luma8_hit || entropy.hot_chroma_hit ||
               entropy.hot_chroma_level_hit || entropy.hot_luma8_level_hit),
    .initialized(entropy.initialized[entropy.request_context]),
    .forward_hot(entropy.bridge.forward_hot), .lookup(entropy.bridge.lookup_valid),
    .same_edge_update(entropy.bridge.forward_updated), .command_valid(entropy.cmd_valid), .command_ready(entropy.cmd_ready),
    .generic_lookup(entropy.context_lookup), .other_generic_hit(entropy.pair_lookup_hit),
    .request_index(entropy.request_context), .generic_index(entropy.lookup_index[entropy.owner]),
    .mirror_context(entropy.hot_cbf_value), .global_context(entropy.context_bank[entropy.request_context]),
    .retiring_context({entropy.rsp_state, entropy.rsp_mps}), .command_context({entropy.cmd_state, entropy.cmd_mps})
);
