module qpel_luma4_gather_tb (
    input logic clk, reset,
    input logic invalidate_valid,
    output logic invalidate_ready,
    input logic request_valid,
    output logic request_ready,
    input logic [15:0] request_handle,
    input logic signed [15:0] request_x, request_y,
    input logic [1:0] request_fraction_x, request_fraction_y,
    input logic observe_ready,
    output logic window_valid, window_ready, window_error,
    output logic [1:0] window_fraction_x, window_fraction_y,
    output logic [5:0][8:0][7:0] window,
    output logic fetch_valid,
    input logic fetch_ready,
    output logic [15:0] fetch_handle,
    output logic [11:0] fetch_x, fetch_y,
    input logic fetch_response_valid,
    output logic fetch_response_ready,
    input logic [255:0] fetch_response_data,
    input logic fetch_response_error,
    output logic out_valid,
    input logic out_ready,
    output logic [3:0][7:0] pixels
);
    logic luma_ready;

    avc_uhd_qpel_luma4_gather gather (.*);
    assign window_ready = observe_ready && (window_error || luma_ready);

    avc_uhd_qpel_luma4 predict (
        .clk, .reset, .window,
        .in_valid(window_valid && observe_ready && !window_error), .in_ready(luma_ready),
        .fraction_x(window_fraction_x), .fraction_y(window_fraction_y),
        .out_valid, .out_ready, .pixels
    );
endmodule
