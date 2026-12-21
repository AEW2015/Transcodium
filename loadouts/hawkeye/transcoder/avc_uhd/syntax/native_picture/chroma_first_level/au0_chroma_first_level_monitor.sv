module au0_chroma_first_level_monitor (
    input logic clk, rst, begin_slice, end_slice,
    input logic map_finishes, early_start, dc, request, inferred_last,
    input logic [3:0] remaining
);
    int handle;
    int unsigned dc_starts, ac_starts, fallbacks, inferred;

    initial begin
        handle = $fopen("chroma-first-level.log", "w");
        if (handle == 0) $fatal(1, "could not open native early chroma level receipt");
    end

    always @(posedge clk) begin
        if (rst || begin_slice) begin
            dc_starts <= 0;
            ac_starts <= 0;
            fallbacks <= 0;
            inferred <= 0;
        end else if (end_slice) begin
            $fdisplay(handle, "%0d %0d %0d %0d", dc_starts, ac_starts, fallbacks, inferred);
        end else if (map_finishes) begin
            if (request || (dc && remaining > 4'd4) ||
                (inferred_last ? remaining == (dc ? 4'd4 : 4'd15) : remaining == 0))
                $fatal(1, "unsafe map-completion coefficient admission");
            if (!early_start) fallbacks <= fallbacks + 1;
            else if (dc) dc_starts <= dc_starts + 1;
            else ac_starts <= ac_starts + 1;
            if (inferred_last) inferred <= inferred + 1;
        end
    end
endmodule

bind sony_native_row_pixels_tb au0_chroma_first_level_monitor chroma_first_level_monitor_inst (
    .clk, .rst, .begin_slice(event_valid && event_ready), .end_slice(done_valid && done_ready),
    .map_finishes(entropy.transform_8x8 ? entropy.intra8.chroma.map_finishes : entropy.intra16.chroma.map_finishes),
    .early_start(entropy.transform_8x8 ? entropy.intra8.chroma.early_level_start : entropy.intra16.chroma.early_level_start),
    .dc(entropy.transform_8x8 ? entropy.intra8.chroma.is_dc : entropy.intra16.chroma.is_dc),
    .request(entropy.request_valid), .inferred_last(!entropy.rsp_bin),
    .remaining(entropy.transform_8x8 ? entropy.intra8.chroma.remaining_levels : entropy.intra16.chroma.remaining_levels)
);
