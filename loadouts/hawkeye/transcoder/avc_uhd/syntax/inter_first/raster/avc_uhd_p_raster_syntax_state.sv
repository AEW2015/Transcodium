// Bottom syntax edges for the previous row and the right edge of the preceding
// macroblock. Raster QP history remains valid when the left neighbor clears.
module avc_uhd_p_raster_syntax_state #(
    parameter int COLUMNS = 240
) (
    input  logic clk, reset, new_slice, begin_mb,
    input  logic [5:0] initial_qp,
    input  logic skip_valid, skip_bin,
    input  logic header_valid,
    input  logic [1:0] luma_right, luma_bottom,
    input  logic [1:0] chroma_pattern,
    input  logic [5:0] qp,
    input  logic qp_delta_nonzero, transform_8x8,
    input  logic coefficient_valid,
    input  logic [3:0] coefficient_index,
    input  logic coefficient_coded,
    input  logic commit_mb,

    output logic [15:0] mb_address,
    output logic [7:0] mb_x, mb_y,
    output logic left_available, top_available, left_skipped, top_skipped,
    output logic [1:0] left_luma_right_edge, top_luma_bottom_edge,
    output logic [1:0] left_chroma_pattern, top_chroma_pattern,
    output logic [1:0] left_chroma_dc_coded, top_chroma_dc_coded,
    output logic [3:0] left_chroma_ac_coded, top_chroma_ac_coded,
    output logic left_transform_8x8, top_transform_8x8,
    output logic [5:0] previous_qp,
    output logic previous_qp_delta_nonzero
);
    typedef struct packed {
        logic skipped, transform_8x8;
        logic [1:0] luma, chroma, chroma_dc;
        logic [3:0] chroma_ac;
    } edge_t;
    edge_t bottom_row[COLUMNS];
    edge_t left_edge, top_edge, right_current, bottom_current;
    logic [5:0] current_qp;
    logic current_delta_nonzero;
    logic [7:0] next_column;

    assign next_column = mb_x == 8'(COLUMNS - 1) ? 8'd0 : mb_x + 1'b1;
    assign left_available = mb_x != 0;
    assign top_available = mb_y != 0;
    assign {left_skipped, left_transform_8x8, left_luma_right_edge, left_chroma_pattern,
            left_chroma_dc_coded, left_chroma_ac_coded} = left_available ? left_edge : '0;
    assign {top_skipped, top_transform_8x8, top_luma_bottom_edge, top_chroma_pattern,
            top_chroma_dc_coded, top_chroma_ac_coded} = top_available ? top_edge : '0;

    always_ff @(posedge clk) begin
        if (reset || new_slice) begin
            {mb_address, mb_x, mb_y} <= '0;
            previous_qp <= initial_qp;
            previous_qp_delta_nonzero <= 0;
        end else begin
            if (begin_mb) begin
                {right_current, bottom_current} <= '0;
                {current_qp, current_delta_nonzero} <= {previous_qp, 1'b0};
            end
            if (skip_valid) begin
                right_current.skipped <= skip_bin;
                bottom_current.skipped <= skip_bin;
            end
            if (header_valid) begin
                right_current.luma <= luma_right;
                bottom_current.luma <= luma_bottom;
                {right_current.chroma, bottom_current.chroma} <= {chroma_pattern, chroma_pattern};
                {right_current.transform_8x8, bottom_current.transform_8x8} <= {2{transform_8x8}};
                {current_qp, current_delta_nonzero} <= {qp, qp_delta_nonzero};
            end
            if (coefficient_valid) begin
                case (coefficient_index)
                    4: {right_current.chroma_dc[0], bottom_current.chroma_dc[0]} <= {2{coefficient_coded}};
                    5: {right_current.chroma_dc[1], bottom_current.chroma_dc[1]} <= {2{coefficient_coded}};
                    7: right_current.chroma_ac[0] <= coefficient_coded;
                    8: bottom_current.chroma_ac[0] <= coefficient_coded;
                    9: {right_current.chroma_ac[1], bottom_current.chroma_ac[1]} <= {2{coefficient_coded}};
                    11: right_current.chroma_ac[2] <= coefficient_coded;
                    12: bottom_current.chroma_ac[2] <= coefficient_coded;
                    13: {right_current.chroma_ac[3], bottom_current.chroma_ac[3]} <= {2{coefficient_coded}};
                    default: begin end
                endcase
            end
            if (commit_mb) begin
                {previous_qp, previous_qp_delta_nonzero} <= {current_qp, current_delta_nonzero};
                mb_address <= mb_address + 1'b1;
                mb_x <= next_column;
                if (next_column == 0) mb_y <= mb_y + 1'b1;
                left_edge <= right_current;
                top_edge <= bottom_row[next_column];
                bottom_row[mb_x] <= bottom_current;
            end
        end
    end
endmodule
