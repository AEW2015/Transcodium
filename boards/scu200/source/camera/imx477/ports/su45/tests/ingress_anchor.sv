`timescale 1ns/1ps
// Substitute only the YUYV stream at the ISP output. No sensor or PCIe.
module ingress_anchor #(parameter int FIFO_AW=10) (
    input logic clk, reset, word_valid, word_sof, word_eol,
    input logic [31:0] word_data,
    input logic [63:0] word_frame_id, word_capture_ticks,
    output logic [63:0] source_frame_id, source_capture_ticks,
    output logic error, byte_valid, byte_first, byte_last, byte_abort, byte_key,
    output logic [7:0] byte_data,
    input logic byte_ready,
    output logic [FIFO_AW:0] count,
    output logic [8:0] moving, output logic blocked, overrun
);
    wire pixel_valid, pixel_ready, source_valid, source_ready, source_good;
    wire [1:0] pixel_plane;
    wire [10:0] pixel_x, pixel_y;
    wire [31:0] pixel_data;
    imx477_stream_ingress #(.FIFO_AW(FIFO_AW)) ingress (.camera_fault(1'b0), .*);
    assign count = ingress.count;
    assign overrun = ingress.selected && ingress.count[FIFO_AW];
    assign blocked = pixel_valid && !pixel_ready;
    su65_av1_stream encoder (.*);
    assign moving = encoder.schedule.moving;
endmodule
