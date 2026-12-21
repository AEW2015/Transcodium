module au0_sign_first_monitor (
    input logic clk, rst, begin_slice, end_slice,
    input logic dc_chain, dc_ready, ac_chain, ac_ready, cmd_valid, cmd_ready
);
    int stream;
    int unsigned dc_offers, ac_offers, dc_accepts, ac_accepts, direct_commands;

    initial begin
        stream = $fopen("sign-first.log", "w");
        if (stream == 0) $fatal(1, "could not open SIGN-to-FIRST monitor log");
    end

    always @(posedge clk) begin
        if (rst || begin_slice) begin
            dc_offers <= 0;
            ac_offers <= 0;
            dc_accepts <= 0;
            ac_accepts <= 0;
            direct_commands <= 0;
        end else if (end_slice) begin
            $fdisplay(stream, "%0d %0d %0d %0d %0d", dc_offers, ac_offers, dc_accepts, ac_accepts, direct_commands);
        end else if (dc_chain || ac_chain) begin
            if (dc_chain && ac_chain) $fatal(1, "I16 DC and AC offered simultaneous SIGN successors");
            if (dc_chain) begin
                dc_offers <= dc_offers + 1;
                if (dc_ready) dc_accepts <= dc_accepts + 1;
            end
            if (ac_chain) begin
                ac_offers <= ac_offers + 1;
                if (ac_ready) ac_accepts <= ac_accepts + 1;
            end
            if (((dc_chain && dc_ready) || (ac_chain && ac_ready)) && cmd_valid && cmd_ready)
                direct_commands <= direct_commands + 1;
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_sign_first_monitor sign_first_monitor_inst (
    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .dc_chain(entropy.intra16.dc.coefficient.chain_offer), .dc_ready(entropy.intra16.dc.coefficient.bin_req_ready),
    .ac_chain(entropy.intra16.ac.coefficient.chain_offer), .ac_ready(entropy.intra16.ac.coefficient.bin_req_ready),
    .cmd_valid(entropy.cmd_valid), .cmd_ready(entropy.cmd_ready)
);
