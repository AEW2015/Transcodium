// Neighbor state for consecutive coded, single-list 16x16 inter macroblocks
// across the first row of a slice. The top neighbors are unavailable.
module avc_uhd_toprow_inter_state (
    input  logic clk, reset,
    input  logic new_slice, begin_mb,
    input  logic motion_valid,
    input  logic signed [15:0] current_mvd_x, current_mvd_y,
    input  logic signed [15:0] current_mv_x, current_mv_y,
    input  logic header_valid,
    input  logic [1:0] luma_right_edge,
    input  logic [1:0] chroma_pattern,
    input  logic [5:0] qp,
    input  logic qp_delta_nonzero, transform_8x8,
    input  logic coefficient_valid,
    input  logic [3:0] coefficient_index,
    input  logic coefficient_coded,
    input  logic retire_valid, retire_end_of_slice, retire_error,

    output logic [15:0] mb_address,
    output logic left_available,
    output logic [1:0] left_luma_right_edge, left_chroma_pattern, left_chroma_dc_coded,
    output logic [3:0] left_chroma_ac_coded,
    output logic [5:0] left_qp,
    output logic left_qp_delta_nonzero, left_transform_8x8,
    output logic [7:0] left_abs_mvd_x, left_abs_mvd_y,
    output logic signed [15:0] left_mv_x, left_mv_y
);
    logic [1:0] right_luma, chroma, chroma_dc;
    logic [3:0] chroma_ac;
    logic [5:0] macroblock_qp;
    logic delta_nonzero, transform8;
    logic [7:0] abs_mvd_x, abs_mvd_y;
    logic signed [15:0] mv_x, mv_y;

    function automatic logic [7:0] magnitude(input logic signed [15:0] difference);
        logic [15:0] absolute;
        absolute = difference[15] ? 16'(-difference) : 16'(difference);
        return absolute > 70 ? 8'd70 : absolute[7:0];
    endfunction

    always_ff @(posedge clk) begin
        if (reset || new_slice) begin
            mb_address <= 0;
            left_available <= 0;
            {left_luma_right_edge, left_chroma_pattern, left_chroma_dc_coded, left_chroma_ac_coded} <= '0;
            {left_qp, left_qp_delta_nonzero, left_transform_8x8} <= '0;
            {left_abs_mvd_x, left_abs_mvd_y, left_mv_x, left_mv_y} <= '0;
        end else begin
            if (begin_mb) begin
                {right_luma, chroma, chroma_dc, chroma_ac} <= '0;
                {macroblock_qp, delta_nonzero, transform8} <= '0;
                {abs_mvd_x, abs_mvd_y, mv_x, mv_y} <= '0;
            end
            if (motion_valid) begin
                abs_mvd_x <= magnitude(current_mvd_x);
                abs_mvd_y <= magnitude(current_mvd_y);
                {mv_x, mv_y} <= {current_mv_x, current_mv_y};
            end
            if (header_valid) begin
                right_luma <= luma_right_edge;
                {chroma, macroblock_qp, delta_nonzero, transform8} <= {chroma_pattern, qp, qp_delta_nonzero, transform_8x8};
            end
            if (coefficient_valid) begin
                case (coefficient_index)
                    4: chroma_dc[0] <= coefficient_coded;
                    5: chroma_dc[1] <= coefficient_coded;
                    7: chroma_ac[0] <= coefficient_coded;
                    9: chroma_ac[1] <= coefficient_coded;
                    11: chroma_ac[2] <= coefficient_coded;
                    13: chroma_ac[3] <= coefficient_coded;
                    default: begin end
                endcase
            end
            if (retire_valid) begin
                left_available <= !retire_error && !retire_end_of_slice;
                if (!retire_error && !retire_end_of_slice) begin
                    mb_address <= mb_address + 1'b1;
                    {left_luma_right_edge, left_chroma_pattern, left_chroma_dc_coded, left_chroma_ac_coded} <=
                        {right_luma, chroma, chroma_dc, chroma_ac};
                    {left_qp, left_qp_delta_nonzero, left_transform_8x8} <= {macroblock_qp, delta_nonzero, transform8};
                    {left_abs_mvd_x, left_abs_mvd_y, left_mv_x, left_mv_y} <= {abs_mvd_x, abs_mvd_y, mv_x, mv_y};
                end
            end
        end
    end
endmodule
