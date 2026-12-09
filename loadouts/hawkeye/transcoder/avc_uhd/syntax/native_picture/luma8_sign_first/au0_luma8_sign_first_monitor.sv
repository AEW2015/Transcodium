module au0_luma8_sign_first_monitor (
    input logic clk, rst, begin_slice, end_slice,
    input logic chain_offer, chain_ready, cmd_valid, cmd_ready,
    input logic forward_decision, recent_hit, shadow_valid,
    input logic [8:0] request_context, retiring_context,
    input logic [6:0] forwarded_state, shadow_state,
    input logic update_valid, decoded_bin, adapted_mps,
    input logic [5:0] adapted_state,
    input logic [8:0] cod_range, cod_offset,
    input logic [15:0] consumed_bits
);
    int counters, trace;
    int unsigned offers, accepted, commands, forward_checks, same_index_forwards, decision_trace_rows;

    initial begin
        counters = $fopen("luma8-sign-first.log", "w");
        trace = $fopen("luma8-decision-trace.log", "w");
        if (counters == 0 || trace == 0) $fatal(1, "Could not open the LUMA8 SIGN and arithmetic monitors");
    end

    always @(posedge clk) begin
        if (rst || begin_slice) begin
            offers <= 0;
            accepted <= 0;
            commands <= 0;
            forward_checks <= 0;
            same_index_forwards <= 0;
            decision_trace_rows <= 0;
        end else if (end_slice) begin
            $fdisplay(counters, "%0d %0d %0d %0d %0d %0d", offers, accepted, commands,
                      forward_checks, same_index_forwards, decision_trace_rows);
            $fflush(trace);
        end else begin
            if (chain_offer) begin
                offers <= offers + 1;
                if (request_context < 426 || request_context > 430)
                    $fatal(1, "SIGN successor did not offer a LUMA8 FIRST context");
                if (chain_ready) begin
                    accepted <= accepted + 1;
                    if (cmd_valid && cmd_ready) commands <= commands + 1;
                    if (forward_decision) begin
                        if (!shadow_valid || forwarded_state != shadow_state)
                            $fatal(1, "LUMA8 successor showed a stale real bridge context");
                        forward_checks <= forward_checks + 1;
                        if (recent_hit) same_index_forwards <= same_index_forwards + 1;
                    end
                end
            end
            if (update_valid && retiring_context >= 426 && retiring_context <= 435) begin
                decision_trace_rows <= decision_trace_rows + 1;
                $fdisplay(trace, "%0d %0d %0d %0d %0d %0d %0d", retiring_context,
                          decoded_bin, adapted_state, adapted_mps, cod_range, cod_offset, consumed_bits);
            end
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_luma8_sign_first_monitor luma8_sign_monitor_inst (
    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .chain_offer(entropy.intra8.luma.coefficient.chain_offer),
    .chain_ready(entropy.intra8.luma.coefficient.bin_req_ready),
    .cmd_valid(entropy.cmd_valid), .cmd_ready(entropy.cmd_ready),
    .forward_decision(entropy.bridge.forward_decision), .recent_hit(entropy.bridge.recent_hit),
    .shadow_valid(entropy.initialized[entropy.request_context]), .request_context(entropy.request_context),
    .forwarded_state(entropy.bridge.decision_context), .shadow_state(entropy.context_bank[entropy.request_context]),
    .retiring_context(entropy.update_index[3]), .update_valid(entropy.update_valid[3]),
    .decoded_bin(entropy.rsp_bin), .adapted_mps(entropy.update_mps[3]), .adapted_state(entropy.update_state[3]),
    .cod_range(entropy.arithmetic_range), .cod_offset(entropy.arithmetic_offset), .consumed_bits(entropy.bits_read)
);
