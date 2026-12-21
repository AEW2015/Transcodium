// Current-slice luma coded flags at 4x4 resolution for mixed transform neighbors.
module avc_uhd_p_raster_luma_flags #(
    parameter int COLUMNS = 240
) (
    input logic clk, reset, new_slice, begin_mb, commit_mb,
    input logic [7:0] mb_x,
    input logic left_available, top_available,
    input logic header_valid, detailed_header,
    input logic [1:0] right_pattern, bottom_pattern,
    input logic luma_block_valid,
    input logic [3:0] luma_block_index,
    input logic luma_block_coded,
    output logic [3:0] left_coded, top_coded
);
    logic [3:0] above_line[COLUMNS], left_flags, top_flags, right_current, bottom_current;

    assign left_coded = left_available ? left_flags : '0;
    assign top_coded = top_available ? top_flags : '0;

    always_ff @(posedge clk) begin
        if (reset || new_slice) begin
            {left_flags, top_flags, right_current, bottom_current} <= '0;
        end else begin
            if (begin_mb) begin
                top_flags <= top_available ? above_line[mb_x] : '0;
                {right_current, bottom_current} <= '0;
            end
            if (header_valid && !detailed_header) begin
                right_current <= {{2{right_pattern[1]}}, {2{right_pattern[0]}}};
                bottom_current <= {{2{bottom_pattern[1]}}, {2{bottom_pattern[0]}}};
            end
            if (luma_block_valid) begin
                if (luma_block_index[2] && luma_block_index[0])
                    right_current[{luma_block_index[3], luma_block_index[1]}] <= luma_block_coded;
                if (luma_block_index[3] && luma_block_index[1])
                    bottom_current[{luma_block_index[2], luma_block_index[0]}] <= luma_block_coded;
            end
            if (commit_mb) begin
                left_flags <= right_current;
                above_line[mb_x] <= bottom_current;
            end
        end
    end
endmodule
