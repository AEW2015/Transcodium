`timescale 1ns/1ps
// SPDX-License-Identifier: 0BSD
// Test harness for the ProRes decode, luma scaler and coefficient path.
module avant_prores_luma_transform_tb #(
    parameter int LANES = 2,
    parameter int DIRECT_STREAM = 1,
    parameter int BUFFER_PAYLOAD = 0
) (
    input wire clk, reset,
    input wire in_valid, in_last,
    input wire [7:0] in_data,
    output wire in_ready,
    output wire status_valid, bad_frame,
    output wire [3:0] status,
    output wire [4:0] profile_activity,
    output wire decoder_stall,
    output wire scaled_accept, scaled_stall,
    output wire [12:0] scaled_x, scaled_y,
    output wire [31:0] scaled_data,
    input wire [7:0] qindex,
    output wire qindex_supported,
    output wire coefficient_valid, projection_ready,
    input wire coefficient_ready,
    output wire [5:0] tile_x, tile_y,
    output wire [2:0] frequency_y,
    output wire [111:0] coefficients,
    output wire level_valid,
    output wire [5:0] level_tile_x, level_tile_y,
    output wire [2:0] level_frequency_y,
    output wire [71:0] levels
);
    wire frame_valid, sample_valid, sample_ready, scale_ready, scale_valid, transform_ready;
    wire [15:0] width, height;
    wire [1:0] plane;
    wire [7:0] keep;
    wire [12:0] x, y;
    wire [79:0] pixels;
    assign bad_frame = (frame_valid && (width != 3840 || height != 2160)) ||
                       (sample_valid && plane == 0 && keep != 8'hff);
    assign sample_ready = plane != 0 || scale_ready;
    assign decoder_stall = sample_valid && !sample_ready;
    assign scaled_accept = scale_valid && transform_ready;
    assign scaled_stall = scale_valid && !transform_ready;

    prores_packet_decode_split #(
        .LANES(LANES), .INTERLEAVED_IDCT(1), .STREAM_CAPTURE(1), .DIRECT_STREAM(DIRECT_STREAM != 0),
        .PARALLEL_PASSES(1),
        .BUFFER_PAYLOAD(BUFFER_PAYLOAD != 0), .PROFILE_ACTIVITY(1)
    ) decoder (
        .clk, .reset, .in_valid, .in_last, .in_data, .in_ready,
        .frame_valid, .frame_ready(1'b1), .width, .height, .slice_count(),
        .color_primaries(), .transfer_characteristics(), .matrix_coefficients(),
        .out_valid(sample_valid), .out_ready(sample_ready), .out_plane(plane),
        .out_x(x), .out_y(y), .out_slice(), .out_pixel(pixels), .out_keep(keep),
        .status_valid, .status_ready(1'b1), .status,
        .trace_index('0), .trace_word(), .trace_seen(), .profile_activity
    );
    prores_scale_plane scaler (
        .clk, .reset, .in_valid(sample_valid && plane == 0), .in_ready(scale_ready),
        .in_x(x), .in_y(y), .in_data(pixels), .idle(), .out_valid(scale_valid),
        .out_ready(transform_ready), .out_x(scaled_x), .out_y(scaled_y), .out_data(scaled_data)
    );
    avant_av1_luma_transform transform (
        .clk, .reset, .sample_valid(scale_valid), .sample_ready(transform_ready),
        .sample_x(scaled_x[10:0]), .sample_y(scaled_y[10:0]), .samples(scaled_data),
        .coefficient_valid, .coefficient_ready(projection_ready), .tile_x, .tile_y, .frequency_y, .coefficients
    );
    avant_av1_luma_quant quantizer (
        .clk, .reset, .qindex, .qindex_supported, .in_valid(coefficient_valid), .in_ready(projection_ready),
        .in_tile_x(tile_x), .in_tile_y(tile_y), .in_frequency_y(frequency_y), .in_coefficients(coefficients),
        .out_valid(level_valid), .out_ready(coefficient_ready),
        .out_tile_x(level_tile_x), .out_tile_y(level_tile_y), .out_frequency_y(level_frequency_y), .out_levels(levels)
    );
endmodule
