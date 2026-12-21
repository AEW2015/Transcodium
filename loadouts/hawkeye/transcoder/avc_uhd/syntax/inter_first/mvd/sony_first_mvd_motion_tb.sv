// Original slice-start skip/type/MVD on one arithmetic state, then real motion prediction.
module sony_first_mvd_motion_tb (
    input logic clk, reset,
    input logic event_valid,
    output logic event_ready,
    input logic [63:0] payload,
    input logic slice_finish,
    output logic slice_complete, slice_error, start_done, start_error,
    output logic [8:0] cod_range, cod_offset,
    output logic [7:0] bits_read,
    output logic [5:0] context_updates,
    input logic signed [6:0] slice_qpy,
    input logic [3:0] mb_slice_type,
    input logic mb_valid, update_ready,
    output logic mb_ready, skip_done, skip_error, result_valid, result_error,
    output logic [5:0] result_mb_type,
    output logic [2:0] result_part_mode0,
    input logic result_ready, accept_mvd,
    output logic mvd_valid, mvd_error, mvd_context_commit, mvd_update_mps,
    output logic [8:0] mvd_update_index,
    output logic [5:0] mvd_update_state,
    output logic signed [15:0] mvd_x, mvd_y,
    output logic fetch_valid,
    input logic fetch_ready,
    output logic [15:0] fetch_handle,
    output logic [1:0] fetch_plane,
    output logic [11:0] fetch_x, fetch_y,
    input logic fetch_response_valid,
    output logic fetch_response_ready,
    input logic [7:0] fetch_response_pixel,
    input logic fetch_response_error,
    output logic out_valid,
    input logic out_ready,
    output logic [1:0] out_plane,
    output logic [3:0] out_x, out_y,
    output logic [7:0] out_pixel,
    output logic out_last, out_error
);
    logic predictor_ready;
    pb_first_mvd_replay_top entropy (
        .clk, .rst(reset), .event_valid, .event_ready, .payload, .slice_finish, .slice_complete, .slice_error,
        .start_done, .start_error, .cod_range, .cod_offset, .bits_read, .context_updates, .slice_model(2'd1),
        .slice_qpy, .mb_valid, .mb_ready, .mb_address(16'd0), .mb_slice_type, .update_ready, .skip_done, .skip_error,
        .result_valid, .result_ready, .result_address(), .result_error, .result_intra(), .result_subtypes(),
        .result_mb_type, .result_parts(), .result_part_width(), .result_part_height(), .result_part_mode0,
        .result_part_mode1(), .sub_enable(1'b0), .sub_valid(), .sub_ready(1'b0), .sub_address(), .sub_error(),
        .sub_types(), .sub_widths(), .sub_heights(), .sub_counts(), .sub_modes(),
        .mvd_valid, .mvd_ready(accept_mvd && predictor_ready), .mvd_error, .mvd_x, .mvd_y,
        .mvd_context_commit, .mvd_update_mps, .mvd_update_index, .mvd_update_state
    );
    avc_uhd_inter_first_predict predictor (
        .clk, .reset, .start_valid(accept_mvd && mvd_valid && !mvd_error), .start_ready(predictor_ready),
        .reference_handle(16'h3124), .origin_x(12'd0), .origin_y(12'd0), .mv_x_qpel(mvd_x), .mv_y_qpel(mvd_y),
        .fetch_valid, .fetch_ready, .fetch_handle, .fetch_plane, .fetch_x, .fetch_y,
        .fetch_response_valid, .fetch_response_ready, .fetch_response_pixel, .fetch_response_error,
        .out_valid, .out_ready, .out_plane, .out_x, .out_y, .out_pixel, .out_last, .out_error
    );
endmodule
