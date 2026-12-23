`timescale 1ns/1ps
// C's replacement interface with an additional, independently scheduled source
// read. Keep key, geometry and enable stable until frame_reset. The caller must
// invalidate the in-place reference after an interruption and restart on a key.
module motion_last (
    input logic clk, frame_reset, key, small_frame, motion_enable,
    input logic [3:0] cost_code, rate_hint,
    input logic [7:0] min_gain_per_sample,
    input logic src_valid,
    output logic src_ready,
    input logic [127:0] src_row,
    input logic rd_ready, wr_valid,
    input logic [127:0] wr_data,
    output logic [127:0] rd_data,
    output logic rd_valid, wr_ready, drained,
    output logic [3:0] selected,
    output logic [15:0] baseline_sad, best_sad, selected_sad
);
    wire req_valid, req_ready, ref_valid, ref_ready, done, storage_drained;
    wire [9:0] req_pair;
    wire [127:0] ref_data;
    wire [14:0] released;
    motion_cache cache (
        .clk, .frame_reset, .key, .small_frame, .motion_enable, .min_gain_per_sample, .cost_code, .rate_hint,
        .src_valid, .src_ready, .src_row, .rd_ready, .rd_data, .rd_valid, .selected,
        .baseline_sad, .best_sad, .selected_sad, .req_valid, .req_ready, .req_pair,
        .ref_valid, .ref_ready, .ref_data, .released, .done);
    last_pairs backing (
        .clk, .frame_reset, .key, .small_frame, .req_valid, .req_ready, .req_pair,
        .rd_ready(ref_ready), .rd_valid(ref_valid), .rd_data(ref_data),
        .released, .wr_valid, .wr_ready, .wr_data, .drained(storage_drained));
    assign drained = storage_drained && done;
endmodule
