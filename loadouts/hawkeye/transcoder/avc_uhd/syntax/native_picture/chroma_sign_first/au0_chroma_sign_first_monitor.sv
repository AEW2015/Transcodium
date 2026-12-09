module au0_chroma_sign_first_monitor (
    input logic clk, rst, begin_slice, end_slice,
    input logic chain_offer, chain_ready, chroma_dc, cmd_valid, cmd_ready,
    input logic forward_decision, global_valid,
    input logic [8:0] request_index, retiring_index,
    input logic [6:0] forwarded_context, global_context,
    input logic write_context, bin_value, next_mps,
    input logic [5:0] next_state,
    input logic [8:0] cod_range, cod_offset,
    input logic [15:0] consumed_bits
);
    int log, trace;
    int unsigned dc_offers, ac_offers, accepted, commands, context_checks, trace_rows;

    initial begin
        log = $fopen("chroma-sign-first.log", "w");
        trace = $fopen("chroma-decision-trace.log", "w");
        if (log == 0 || trace == 0) $fatal(1, "could not open native chroma SIGN trace");
    end

    always @(posedge clk) begin
        if (rst || begin_slice) begin
            dc_offers <= 0;
            ac_offers <= 0;
            accepted <= 0;
            commands <= 0;
            context_checks <= 0;
            trace_rows <= 0;
        end else if (end_slice) begin
            $fdisplay(log, "%0d %0d %0d %0d %0d %0d", dc_offers, ac_offers, accepted, commands, context_checks, trace_rows);
            $fflush(trace);
        end else begin
            if (chain_offer) begin
                if (chroma_dc) dc_offers <= dc_offers + 1;
                else ac_offers <= ac_offers + 1;
                if ((chroma_dc && (request_index < 257 || request_index > 261)) ||
                    (!chroma_dc && (request_index < 266 || request_index > 270)))
                    $fatal(1, "chroma SIGN successor used the wrong DC or AC FIRST range");
                if (chain_ready) begin
                    accepted <= accepted + 1;
                    if (cmd_valid && cmd_ready) commands <= commands + 1;
                    if (forward_decision) begin
                        if (!global_valid || forwarded_context != global_context)
                            $fatal(1, "chroma SIGN successor used a stale context");
                        context_checks <= context_checks + 1;
                    end
                end
            end
            if (write_context && retiring_index >= 257 && retiring_index <= 275) begin
                trace_rows <= trace_rows + 1;
                $fdisplay(trace, "%0d %0d %0d %0d %0d %0d %0d", retiring_index, bin_value, next_state,
                          next_mps, cod_range, cod_offset, consumed_bits);
            end
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_chroma_sign_first_monitor chroma_sign_monitor_inst (
    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .chain_offer(entropy.transform_8x8 ? entropy.intra8.chroma.coefficient.chain_offer : entropy.intra16.chroma.coefficient.chain_offer),
    .chain_ready(entropy.transform_8x8 ? entropy.intra8.chroma.coefficient.bin_req_ready : entropy.intra16.chroma.coefficient.bin_req_ready),
    .chroma_dc(entropy.transform_8x8 ? entropy.intra8.chroma.is_dc : entropy.intra16.chroma.is_dc),
    .cmd_valid(entropy.cmd_valid), .cmd_ready(entropy.cmd_ready), .forward_decision(entropy.bridge.forward_decision),
    .global_valid(entropy.initialized[entropy.request_context]), .request_index(entropy.request_context),
    .forwarded_context(entropy.bridge.decision_context), .global_context(entropy.context_bank[entropy.request_context]),
    .retiring_index(entropy.update_index[3]), .write_context(entropy.update_valid[3]),
    .bin_value(entropy.rsp_bin), .next_mps(entropy.update_mps[3]), .next_state(entropy.update_state[3]),
    .cod_range(entropy.arithmetic_range), .cod_offset(entropy.arithmetic_offset), .consumed_bits(entropy.bits_read)
);
