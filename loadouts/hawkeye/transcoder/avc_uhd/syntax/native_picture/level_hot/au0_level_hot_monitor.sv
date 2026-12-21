module au0_level_hot_monitor (
    input logic clk, rst, begin_slice, end_slice, accept_decision,
    input logic [8:0] request_index,
    input logic hit, map_hit, initialized,
    input logic [6:0] context_value, authoritative_context,
    input logic use_mirror, use_recent, use_writeback,
    input logic lookup, cmd_valid, cmd_ready, retire
);
    int stream;
    int unsigned reads, warm, cold, mirror_forwards, same_edge_commands, fallback, blocked_commands;
    logic [19:0] seen;
    wire level_context = request_index >= 9'd227 && request_index <= 9'd246;

    initial begin
        stream = $fopen("level-hot.log", "w");
        if (stream == 0) $fatal(1, "could not open I16 level context monitor");
    end

    always @(posedge clk) begin
        if (rst || begin_slice) begin
            reads <= 0;
            warm <= 0;
            cold <= 0;
            mirror_forwards <= 0;
            same_edge_commands <= 0;
            fallback <= 0;
            blocked_commands <= 0;
            seen <= '0;
        end else if (end_slice) begin
            $fdisplay(stream, "%0d %0d %0d %0d %0d %0d %0d %0d", reads, warm, cold, mirror_forwards,
                      same_edge_commands, fallback, blocked_commands, $countones(seen));
        end else if (accept_decision && level_context) begin
            reads <= reads + 1;
            seen[5'(request_index - 9'd227)] <= 1;
            if (map_hit || hit != initialized || (hit && context_value != authoritative_context))
                $fatal(1, "I16 level mirror disagrees with authoritative state for %0d", request_index);
            if (hit) warm <= warm + 1;
            else cold <= cold + 1;
            if (lookup) fallback <= fallback + 1;
            if (use_mirror) begin
                if (!hit || use_recent || use_writeback || !cmd_valid || lookup)
                    $fatal(1, "I16 mirror priority or forwarding changed for %0d", request_index);
                mirror_forwards <= mirror_forwards + 1;
                if (retire && cmd_ready) same_edge_commands <= same_edge_commands + 1;
                if (!cmd_ready) blocked_commands <= blocked_commands + 1;
            end
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_level_hot_monitor level_hot_monitor_inst (
    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .accept_decision(entropy.request_valid && entropy.request_ready && entropy.request_mode == 0),
    .request_index(entropy.request_context), .hit(entropy.hot_level_hit), .map_hit(entropy.hot_map_hit),
    .initialized(entropy.initialized[entropy.request_context]), .context_value(entropy.hot_level_value),
    .authoritative_context(entropy.context_bank[entropy.request_context]), .use_mirror(entropy.bridge.forward_hot),
    .use_recent(entropy.bridge.forward_recent), .use_writeback(entropy.bridge.forward_updated),
    .lookup(entropy.bridge.lookup_valid), .cmd_valid(entropy.cmd_valid), .cmd_ready(entropy.cmd_ready),
    .retire(entropy.response_valid && entropy.response_ready)
);
