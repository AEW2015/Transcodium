module au0_context_handoff_profile (
    input logic clk, reset, begin_slice, end_slice,
    input logic [15:0] first_mb,
    input logic read_response, already_initialized, command_accepted
);
    logic active;
    logic [15:0] start_address;
    int trace;
    int unsigned forwarded, blocked, cold;

    initial begin
        trace = $fopen("au0-context-handoff.log", "w");
        if (trace == 0) $fatal(1, "failed to open AU0 context profile");
    end

    always @(posedge clk) begin
        if (reset || begin_slice) begin
            active <= begin_slice && !reset;
            start_address <= first_mb;
            forwarded <= 0;
            blocked <= 0;
            cold <= 0;
        end else if (active && end_slice) begin
            active <= 0;
            $fwrite(trace, "%0d %0d %0d %0d\n", start_address, forwarded, blocked, cold);
            $fflush(trace);
        end else if (active && read_response) begin
            if (already_initialized && command_accepted) forwarded <= forwarded + 1;
            if (already_initialized && !command_accepted) blocked <= blocked + 1;
            if (!already_initialized) cold <= cold + 1;
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_context_handoff_profile context_profile (
    .clk, .reset(rst), .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready), .first_mb,
    .read_response(entropy.bridge.phase == 2'd1 && entropy.context_valid),
    .already_initialized(entropy.context_known), .command_accepted(entropy.cmd_valid && entropy.cmd_ready)
);
