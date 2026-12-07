`timescale 1ns/1ps

// Standalone streaming codec profile. The packet transport can retain its
// existing compressed buffers while this profile uses no pixel-surface AXI.
module prores_transcode_stripe #(
    parameter int DECODER_LANES = 2,
    parameter bit PARALLEL_IDCT_PASSES = 0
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
    prores_transcode_stripe_core #(
        .DECODER_LANES(DECODER_LANES), .PARALLEL_IDCT_PASSES(PARALLEL_IDCT_PASSES)
    ) codec (
        .clk, .reset, .in_valid, .in_last, .in_data, .in_ready,
        .in_pair(1'b0), .in_second(8'd0), .in_second_last(1'b0), .pair_ready(),
        .byte_valid, .byte_ready, .byte_data, .byte_last, .keyframe, .frame_rejected, .error, .stream_error
    );
endmodule

// Input reservoir presents one or two sequential bytes. The first byte is
// consumed on in_valid && in_ready. Consume the second only on pair_ready.
module prores_transcode_stripe_wide #(
    parameter int DECODER_LANES = 4,
    parameter bit PARALLEL_IDCT_PASSES = 1,
    parameter int REFERENCE_CONTEXTS = 1,
    parameter bit LEVEL_41 = 0
) (
    input  logic clk, reset,
    input  logic in_valid, in_last,
    input  logic [7:0] in_data,
    output logic in_ready,
    input  logic in_pair, in_second_last,
    input  logic [7:0] in_second,
    output logic pair_ready,
    output logic byte_valid,
    input  logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, keyframe, frame_rejected, error,
    output logic stream_error
);
    prores_transcode_stripe_core #(
        .DECODER_LANES(DECODER_LANES), .PARALLEL_IDCT_PASSES(PARALLEL_IDCT_PASSES),
        .WIDE_INPUT(1), .REFERENCE_CONTEXTS(REFERENCE_CONTEXTS), .LEVEL_41(LEVEL_41)
    ) codec (
        .clk, .reset, .in_valid, .in_last, .in_data, .in_ready,
        .in_pair, .in_second, .in_second_last, .pair_ready,
        .byte_valid, .byte_ready, .byte_data, .byte_last, .keyframe, .frame_rejected, .error, .stream_error
    );
endmodule

// Receive one packed DDR beat from the ingress clock bridge. Keep travels
// with data through the FIFO so the decoder can stop on a partial tail.
module prores_transcode_stripe_packed #(
    parameter int DECODER_LANES = 4,
    parameter bit PARALLEL_IDCT_PASSES = 1,
    parameter int REFERENCE_CONTEXTS = 1,
    parameter bit LEVEL_41 = 0
) (
    input  logic clk, reset,
    input  logic in_valid, in_last,
    input  logic [287:0] in_data,
    output logic in_ready,
    output logic byte_valid,
    input  logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, keyframe, frame_rejected, error,
    output logic stream_error
);
    logic first_valid, first_last, first_ready;
    logic second_valid, second_last, pair_ready;
    logic [7:0] first_data, second_data;
    packet_bytes #(.TAG_WIDTH(1), .PAIR_OUTPUT(1)) reservoir (
        .clk, .reset, .beat_valid(in_valid), .beat_ready(in_ready), .beat_last(in_last),
        .beat_data(in_data[255:0]), .beat_keep(in_data[287:256]), .beat_tag(1'b0),
        .byte_valid(first_valid), .byte_ready(first_ready), .byte_last(first_last), .byte_data(first_data), .byte_tag(),
        .second_valid, .second_last, .second_data, .pair_ready
    );
    prores_transcode_stripe_wide #(
        .DECODER_LANES(DECODER_LANES), .PARALLEL_IDCT_PASSES(PARALLEL_IDCT_PASSES),
        .REFERENCE_CONTEXTS(REFERENCE_CONTEXTS), .LEVEL_41(LEVEL_41)
    ) codec (
        .clk, .reset, .in_valid(first_valid), .in_ready(first_ready), .in_last(first_last), .in_data(first_data),
        .in_pair(second_valid), .in_second_last(second_last), .in_second(second_data), .pair_ready,
        .byte_valid, .byte_ready, .byte_data, .byte_last, .keyframe, .frame_rejected, .error, .stream_error
    );
endmodule

module prores_transcode_stripe_core #(
    parameter int DECODER_LANES = 4,
    parameter bit PARALLEL_IDCT_PASSES = 0,
    parameter bit WIDE_INPUT = 0,
    parameter int REFERENCE_CONTEXTS = 1,
    parameter bit LEVEL_41 = 0
) (
    input  logic clk, reset,
    input  logic in_valid, in_last,
    input  logic [7:0] in_data,
    output logic in_ready,
    input  logic in_pair, in_second_last,
    input  logic [7:0] in_second,
    output logic pair_ready,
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
        .LANES(DECODER_LANES), .INTERLEAVED_IDCT(1), .PARALLEL_IDCT_PASSES(PARALLEL_IDCT_PASSES),
        .READ_CLEAR(1), .STREAM_CAPTURE(1), .WIDE_INPUT(WIDE_INPUT)
    ) decoder (
        .clk, .reset, .in_valid, .in_last, .in_data, .in_ready,
        .in_pair, .in_second, .in_second_last, .pair_ready,
        .frame_valid(picture_valid), .frame_ready(capture_ready), .width, .height, .slice_count(),
        .color_primaries(), .transfer_characteristics(), .matrix_coefficients(),
        .out_valid(sample_valid), .out_ready(sample_ready), .out_plane(sample_plane),
        .out_x(sample_x), .out_y(sample_y), .out_slice(), .out_pixel(sample_data), .out_keep(sample_keep),
        .status_valid, .status_ready(capture_ready), .status
    );

    prores_stripe_av1 #(.REFERENCE_CONTEXTS(REFERENCE_CONTEXTS), .LEVEL_41(LEVEL_41)) video (
        .clk, .reset, .sample_valid(sample_valid && (&sample_keep)), .sample_ready,
        .sample_plane, .sample_x, .sample_y, .sample_data,
        .frame_valid(status_valid), .frame_supported(status == 0 && width == 3840 && height == 2160),
        .frame_ready(capture_ready), .frame_rejected, .byte_valid, .byte_ready, .byte_data, .byte_last,
        .keyframe, .error
    );
endmodule
