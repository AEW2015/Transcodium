`timescale 1ns/1ps
// Codec-only prototype. The read and write ports are observation taps.
module onchip_top (
    input logic clk,reset,key,coarse,
    input logic [4:0] sb_x_last, sb_y_last,
    input logic [15:0] step_q12,budget,
    input logic [127:0] pixels,
    input logic row_valid,byte_ready,available,source_good,source_valid,
    output logic [10:0] block_x,block_y,
    output logic start,byte_valid,byte_last,byte_abort,
    output logic [1:0] plane,
    output logic [7:0] byte_data,
    output logic [127:0] rd_data,wr_data,
    output logic rd_valid,rd_ready,wr_valid,wr_ready
);
    fpv_last codec(.*);
    last_ram ram(.frame_reset(reset), .small_frame(sb_x_last==9), .*);
endmodule
