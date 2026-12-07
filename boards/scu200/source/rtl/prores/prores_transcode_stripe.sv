`timescale 1ns/1ps

// Standalone streaming codec profile. The packet transport can retain its
// existing compressed buffers while this profile uses no pixel-surface AXI.
module prores_transcode_stripe #(
    parameter int DECODER_LANES = 2
) (
    input  logic clk, reset,
    input  logic in_valid, in_last,
    input  logic [7:0] in_data,
    output logic in_ready,
    output logic byte_valid,
    input  logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, keyframe, frame_rejected, error,
    output logic stream_error
);
    logic picture_valid, capture_ready;
    logic [15:0] width, height;
    logic sample_valid, sample_ready;
    logic [1:0] sample_plane;
    logic [12:0] sample_x, sample_y;
    logic [79:0] sample_data;
    logic [7:0] sample_keep;
    logic status_valid;
    logic [3:0] status;
    assign stream_error = error || frame_rejected;

    prores_packet_decode_split #(
        .LANES(DECODER_LANES), .INTERLEAVED_IDCT(1), .READ_CLEAR(1), .STREAM_CAPTURE(1)
    ) decoder (
        .clk, .reset, .in_valid, .in_last, .in_data, .in_ready,
        .frame_valid(picture_valid), .frame_ready(capture_ready), .width, .height, .slice_count(),
        .color_primaries(), .transfer_characteristics(), .matrix_coefficients(),
        .out_valid(sample_valid), .out_ready(sample_ready), .out_plane(sample_plane),
        .out_x(sample_x), .out_y(sample_y), .out_slice(), .out_pixel(sample_data), .out_keep(sample_keep),
        .status_valid, .status_ready(capture_ready), .status
    );

    prores_stripe_av1 video (
        .clk, .reset, .sample_valid(sample_valid && (&sample_keep)), .sample_ready,
        .sample_plane, .sample_x, .sample_y, .sample_data,
        .frame_valid(status_valid), .frame_supported(status == 0 && width == 3840 && height == 2160),
        .frame_ready(capture_ready), .frame_rejected, .byte_valid, .byte_ready, .byte_data, .byte_last,
        .keyframe, .error
    );
endmodule
