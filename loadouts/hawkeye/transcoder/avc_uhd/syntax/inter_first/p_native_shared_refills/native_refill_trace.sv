module native_refill_trace (
    input logic clk,
    input logic slice_start,
    input logic [15:0] slice_first_mb,
    input logic mb_start,
    input logic [15:0] mb_address,
    input logic group_start, window_retire,
    input logic fetch_valid, fetch_ready, response_retire,
    input logic [1:0] fetch_plane,
    input logic [11:0] fetch_x, fetch_y,
    input logic inter_chunk, intra_chunk,
    input logic [3:0] inter_index,
    input logic [2:0] intra_index
);
    integer trace;
    int unsigned cycle, start_cycle, offer_cycle;
    logic held, refilled;
    logic [15:0] active_mb;

    initial begin
        trace = $fopen("bank-a-events.txt", "w");
        if (trace == 0) $fatal(1, "could not create native Bank A event trace");
        cycle = 0;
        held = 0;
        refilled = 0;
    end

    always @(posedge clk) begin
        cycle <= cycle + 1;
        if (slice_start)
            $fwrite(trace, "S %0d %0d\n", cycle, slice_first_mb);
        if (mb_start)
            active_mb <= mb_address;
        if (group_start)
            start_cycle <= cycle;
        if (fetch_valid && !held)
            offer_cycle <= cycle;
        held <= fetch_valid && !fetch_ready;
        if (response_retire)
            $fwrite(trace, "R %0d\n", cycle);
        if (fetch_valid && fetch_ready) begin
            if (!refilled)
                $fwrite(trace, "W %0d\n", start_cycle);
            $fwrite(trace, "Q %0d %0d %0d %0d %0d\n", cycle, held ? offer_cycle : cycle,
                    fetch_plane, fetch_x, fetch_y);
            refilled <= 1;
        end
        if (window_retire && refilled) begin
            $fwrite(trace, "E %0d\n", cycle);
            refilled <= 0;
        end
        if (inter_chunk)
            $fwrite(trace, "C %0d %0d %0d 1\n", cycle, active_mb, inter_index);
        if (intra_chunk)
            $fwrite(trace, "C %0d %0d %0d %0d\n", cycle, active_mb,
                    intra_index < 4 ? int'(intra_index) : intra_index == 4 ? 4 : 8, intra_index < 4 ? 1 : 4);
    end
endmodule

bind sony_p_raster_tb native_refill_trace trace_bank_a (
    .clk,
    .slice_start(event_valid && event_ready), .slice_first_mb(first_mb_in_slice),
    .mb_start(mb_valid && mb_ready), .mb_address(macroblock_address),
    .group_start(predictor.accepted_group), .window_retire(predictor.accepted_window),
    .fetch_valid, .fetch_ready, .response_retire(fetch_response_valid && fetch_response_ready),
    .fetch_plane, .fetch_x, .fetch_y,
    .inter_chunk(recon_valid && recon_ready && !recon_error), .inter_index(recon_index),
    .intra_chunk(intra_pixels_valid && recon_ready && !intra_pixels_error), .intra_index(intra_pixels_index)
);
