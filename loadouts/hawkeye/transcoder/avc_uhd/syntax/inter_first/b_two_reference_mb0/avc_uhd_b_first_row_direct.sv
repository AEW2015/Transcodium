// Spatial Direct for a progressive first-row macroblock with one active
// left reference and a uniform co-located zero decision over the block.
module avc_uhd_b_first_row_direct (
    input  logic [1:0] left_list_valid,
    input  logic signed [15:0] left_mv_x, left_mv_y,
    input  logic colocated_intra, colocated_long_term, colocated_partition_16x16,
    input  logic [3:0] colocated_l0_is_ref0,
    input  logic [63:0] colocated_mv_x, colocated_mv_y,
    output logic supported, result_list,
    output logic signed [15:0] result_mv_x, result_mv_y
);
    logic [3:0] colocated_zero;
    logic zero_motion, uniform;

    for (genvar part = 0; part < 4; ++part) begin : quadrant
        wire signed [15:0] x = colocated_mv_x[part * 16 +: 16];
        wire signed [15:0] y = colocated_mv_y[part * 16 +: 16];
        assign colocated_zero[part] = !colocated_intra && !colocated_long_term && colocated_l0_is_ref0[part] &&
                                      x >= -16'sd1 && x <= 16'sd1 && y >= -16'sd1 && y <= 16'sd1;
    end

    assign zero_motion = colocated_partition_16x16 ? colocated_zero[0] : &colocated_zero;
    assign uniform = colocated_partition_16x16 || (&colocated_zero) || !(|colocated_zero);
    assign supported = (left_list_valid == 2'b01 || left_list_valid == 2'b10) &&
                       (uniform || ({left_mv_x, left_mv_y} == '0));
    assign result_list = left_list_valid[1];
    assign result_mv_x = zero_motion ? 16'sd0 : left_mv_x;
    assign result_mv_y = zero_motion ? 16'sd0 : left_mv_y;
endmodule
