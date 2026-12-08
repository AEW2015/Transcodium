// B spatial Direct for a top-row macroblock with one active L1 neighbor and
// an intra colocated macroblock. The result inherits the left surface and MV.
module avc_uhd_b_spatial_direct_l1 #(
    parameter int REFERENCE_BITS = 16
) (
    input  logic clk, reset, new_slice, begin_mb,
    input  logic motion_accepted, motion_inferred,
    input  logic [REFERENCE_BITS-1:0] motion_reference,
    input  logic retire_valid, retire_keep_neighbor,
    output logic left_direct,

    input  logic direct_valid,
    output logic direct_ready,
    input  logic spatial_direct, direct_8x8_inference, unweighted, single_active_l1, colocated_intra,
    input  logic left_available,
    input  logic signed [15:0] left_mv_x, left_mv_y,
    output logic result_valid,
    input  logic result_ready,
    output logic result_error,
    output logic [REFERENCE_BITS-1:0] result_reference,
    output logic signed [15:0] result_mv_x, result_mv_y
);
    logic current_motion_valid, current_direct, left_has_l1;
    logic [REFERENCE_BITS-1:0] current_reference, left_reference;

    assign direct_ready = !reset && !result_valid;

    always_ff @(posedge clk) begin
        if (reset || new_slice) begin
            {left_direct, left_has_l1, current_motion_valid, result_valid} <= '0;
        end else begin
            if (begin_mb) current_motion_valid <= 0;
            if (motion_accepted) begin
                current_motion_valid <= 1;
                current_direct <= motion_inferred;
                current_reference <= motion_reference;
            end
            if (retire_valid) begin
                left_has_l1 <= retire_keep_neighbor && current_motion_valid;
                if (retire_keep_neighbor && current_motion_valid) begin
                    left_direct <= current_direct;
                    left_reference <= current_reference;
                end
            end
            if (result_valid && result_ready) result_valid <= 0;
            if (direct_valid && direct_ready) begin
                result_valid <= 1;
                result_error <= !(left_available && left_has_l1 && spatial_direct && direct_8x8_inference &&
                                  unweighted && single_active_l1 && colocated_intra);
                result_reference <= left_reference;
                {result_mv_x, result_mv_y} <= {left_mv_x, left_mv_y};
            end
        end
    end
endmodule
