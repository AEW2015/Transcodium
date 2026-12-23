`timescale 1ns/1ps
// J's mapped AV1 lane, pixel ring and linear in-place reference memory.
// The testbench supplies only source I420 blocks. No host-side prediction.
module core (
    input logic clk,reset,key,
    input logic pixel_valid,
    input logic [31:0] pixel_data,
    input logic [6:0] word_index,
    input logic [12:0] block_index,
    output logic pixel_ready, invalid, complete, drained,
    output logic byte_valid, byte_last, byte_abort,
    output logic [7:0] byte_data,
    output logic rd_fire, wr_fire,
    output logic [127:0] wr_data
);
    wire [127:0] rd_data, pixels;
    wire rd_ready,rd_valid,wr_ready,wr_valid,available,start,row_valid;
    wire [10:0] block_x,block_y;
    wire [1:0] plane;
    assign rd_fire=rd_ready && rd_valid;
    assign wr_fire=wr_ready && wr_valid;
    last_ram memory (
        .clk,.frame_reset(reset),.key,.geometry(2'd2),
        .rd_ready,.rd_valid,.rd_data,.wr_valid,.wr_ready,.wr_data,.drained);
    strip_store source (
        .clk,.reset,.blocks(13'd2160),.pixel_valid,.pixel_ready,.pixel_data,
        .pixel_plane(word_index<64 ? 2'd0 : word_index<80 ? 2'd1 : 2'd2),
        .pixel_x({4'd0,word_index}),.pixel_y(block_index),.invalid,.complete,
        .block_x,.block_y,.block_available(available),.release_strip(1'b0),
        .start,.plane,.row_valid,.pixels);
    fpv_last lane (
        .clk,.reset,.key,.coarse(1'b1),.sb_x_last(5'd14),.sb_y_last(5'd8),
        .step_q12(16'd5943),.budget(16'd3269),.rd_data,.rd_valid,.rd_ready,
        .wr_data,.wr_valid,.wr_ready,.pixels,.start,.row_valid,.plane,
        .block_x,.block_y,.available,.source_good(complete),.source_valid(complete),
        .byte_ready(1'b1),.byte_valid,.byte_last,.byte_abort,.byte_data);
endmodule
