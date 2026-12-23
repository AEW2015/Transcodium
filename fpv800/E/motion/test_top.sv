`timescale 1ns/1ps
// Exercise real source arbitration and the full motion memory path. Extra
// outputs monitor internal handshakes without replacing any datapath.
module test_top (
    input logic clk, frame_reset, key, small_frame, motion_enable,
    input logic [7:0] min_gain_per_sample,
    input logic rd_ready, wr_valid,
    input logic [127:0] wr_data,
    output logic [127:0] rd_data,
    output logic rd_valid, wr_ready, drained,
    output logic [3:0] selected,
    output logic [15:0] baseline_sad, best_sad, selected_sad,
    input logic pixel_valid, start,
    input logic [10:0] pixel_x, pixel_y,
    input logic [31:0] pixel_data,
    input logic [1:0] plane,
    output logic pixel_ready, invalid, complete, block_available, row_valid,
    output logic [127:0] pixels,
    output logic src_ready, src_valid, pair_fire, ref_fire, candidate_fire,
    output logic [127:0] src_row, ref_data, candidate_data,
    output logic [9:0] pair_id,
    output logic [3:0] candidate, column,
    output logic overlap, conflict, preempted
);
    strip_store source (
        .clk, .reset(frame_reset), .motion_enable(motion_enable && !key),
        .src_valid,.src_ready,.src_row,.blocks(small_frame ? 13'd960 : 13'd1792),
        .pixel_valid,.pixel_ready,.pixel_plane(pixel_x < 64 ? 2'd0 : pixel_x < 80 ? 2'd1 : 2'd2),
        .pixel_x,.pixel_y,.pixel_data,.invalid,.complete,.block_x(11'd0),.block_y(11'd0),
        .block_available,.release_strip(1'b0),.start,.plane,.row_valid,.pixels);
    motion_last memory (
        .clk,.frame_reset,.key,.small_frame,.motion_enable,.min_gain_per_sample,
        .src_valid,.src_ready,.src_row,.rd_ready,.rd_data,.rd_valid,
        .wr_ready,.wr_data,.wr_valid,.drained,.selected,.baseline_sad,.best_sad,.selected_sad);
    assign pair_fire = memory.req_valid && memory.req_ready;
    assign pair_id = memory.req_pair;
    assign ref_fire = memory.ref_valid && memory.ref_ready;
    assign ref_data = memory.ref_data;
    assign candidate_fire = memory.cache.scan_ready && memory.cache.search_valid;
    assign candidate = memory.cache.sad_candidate;
    assign column = memory.cache.sad_column;
    assign candidate_data = memory.cache.rd_data;
    assign overlap = memory.backing.fetch && memory.backing.put;
    assign conflict = memory.backing.put && memory.backing.remaining != 0 &&
                      memory.backing.rbank == memory.backing.wbank;
    assign preempted = source.reading && source.motion_enable &&
                       source.search_block != source.filled && source.reserved < 2;
endmodule
