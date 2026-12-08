// Join the four-pixel reference predictor to inter macroblock reconstruction.
module avc_uhd_p_packed_reconstruct #(
    parameter int LUMA_WIDTH = 3840,
    parameter int LUMA_HEIGHT = 2160,
    parameter int REFERENCE_BITS = 16
) (
    input logic clk, reset,
    input logic invalidate_valid,
    output logic invalidate_ready,
    input logic start_valid,
    output logic start_ready,
    input logic [REFERENCE_BITS-1:0] reference_handle,
    input logic [11:0] origin_x, origin_y,
    input logic [1:0] partition_shape,
    input logic [3:0][15:0] motion_x_qpel, motion_y_qpel,
    input logic [511:0] luma_weights,
    input logic [127:0] luma4_weights, cb_weights, cr_weights,
    input logic signed [5:0] cb_offset, cr_offset,

    input logic header_valid,
    output logic header_ready,
    input logic [5:0] qp,
    input logic luma_transform4,
    input logic coefficient_valid,
    output logic coefficient_ready,
    input logic [4:0] coefficient_index,
    input logic [1023:0] coefficient_levels,
    input logic end_valid, end_error,
    output logic end_ready,

    output logic fetch_valid,
    input logic fetch_ready,
    output logic [REFERENCE_BITS-1:0] fetch_handle,
    output logic [1:0] fetch_plane,
    output logic [11:0] fetch_x, fetch_y,
    input logic fetch_response_valid,
    output logic fetch_response_ready,
    input logic [255:0] fetch_response_data,
    input logic fetch_response_error,

    output logic out_valid,
    input logic out_ready,
    output logic [3:0] out_index,
    output logic [511:0] out_pixels,
    output logic out_last, out_error
);
    logic predictor_ready, recon_ready, launch;
    logic prediction_valid, prediction_ready, prediction_last, prediction_error;
    logic [1:0] prediction_plane;
    logic [3:0] prediction_x, prediction_y;
    logic [3:0][7:0] prediction_pixels;
    logic header_accepted, worker_coefficient_ready, worker_end_ready;

    assign start_ready = predictor_ready && recon_ready;
    assign launch = start_valid && start_ready;
    assign coefficient_ready = worker_coefficient_ready && header_accepted;
    assign end_ready = worker_end_ready && (header_accepted || end_error);

    always_ff @(posedge clk) begin
        if (reset || launch) header_accepted <= 0;
        else if (header_valid && header_ready) header_accepted <= 1;
    end

    avc_uhd_inter_p_packed_predict #(.LUMA_WIDTH(LUMA_WIDTH), .LUMA_HEIGHT(LUMA_HEIGHT),
        .REFERENCE_BITS(REFERENCE_BITS)) predictor (
        .clk, .reset, .invalidate_valid, .invalidate_ready,
        .start_valid(launch), .start_ready(predictor_ready), .reference_handle, .origin_x, .origin_y,
        .partition_shape, .motion_x_qpel, .motion_y_qpel,
        .fetch_valid, .fetch_ready, .fetch_handle, .fetch_plane, .fetch_x, .fetch_y,
        .fetch_response_valid, .fetch_response_ready, .fetch_response_data, .fetch_response_error,
        .out_valid(prediction_valid), .out_ready(prediction_ready), .out_plane(prediction_plane),
        .out_x(prediction_x), .out_y(prediction_y), .out_pixels(prediction_pixels),
        .out_last(prediction_last), .out_error(prediction_error)
    );

    avc_uhd_inter_packed_reconstruct_worker reconstruct (
        .clk, .reset, .start_valid(launch), .start_ready(recon_ready),
        .luma_weights, .luma4_weights, .cb_weights, .cr_weights, .cb_offset, .cr_offset,
        .header_valid, .header_ready, .qp, .luma_transform4,
        .coefficient_valid(coefficient_valid && coefficient_ready), .coefficient_ready(worker_coefficient_ready),
        .coefficient_index, .coefficient_levels,
        .end_valid(end_valid && end_ready), .end_error, .end_ready(worker_end_ready),
        .prediction_valid, .prediction_ready, .prediction_plane, .prediction_x, .prediction_y,
        .prediction_pixels, .prediction_last, .prediction_error,
        .out_valid, .out_ready, .out_index, .out_pixels, .out_last, .out_error
    );
endmodule
