`timescale 1ns/1ps
// Transparent observer. No force, injection or reference drive.
module probe (
    input  wire         clk, codec_clk, rst_n, credit_reset_n,
    input  wire         bar_write,
    input  wire [9:0]   bar_addr,
    input  wire [31:0]  bar_write_data,
    output wire [31:0]  bar_read_data,
    input  wire         credit_init, credit_return,
    input  wire [11:0]  credit_nh,
    input  wire         rx_valid, rx_sop, rx_eop, rx_bad,
    output wire         rx_ready,
    input  wire [127:0] rx_data,
    input  wire         tx_ready,
    output wire         tx_valid, tx_sop, tx_eop,
    output wire [127:0] tx_data,
    output wire [127:0] rd_data, wr_data,
    output wire         first_ok, frame_ok, prefix_active, ready, valid, packet_end,
    output wire         in_wait, in_fire, in_last, sink_fire, sink_last, ring_wait, lane_fault,
    output wire [3:0] selected,
    output wire [63:0]  qdata,
    output wire         rd_valid, rd_ready, wr_valid, wr_ready
);
    dma_bench_wide dut (.*);
    assign selected = dut.encode.encoders.selected;
    assign rd_data  = dut.encode.encoders.rd_data;
    assign rd_valid = dut.encode.encoders.rd_valid;
    assign rd_ready = dut.encode.encoders.rd_ready;
    assign wr_data  = dut.encode.encoders.wr_data;
    assign wr_valid = dut.encode.encoders.wr_valid;
    assign wr_ready = dut.encode.encoders.wr_ready;
    assign first_ok=dut.encode.encoders.first_ok;
    assign frame_ok=dut.encode.encoders.frame_ok;
    assign prefix_active=dut.encode.encoders.prefix_active;
    assign ready=dut.encode.encoders.out_ready;
    assign valid=dut.encode.encoders.out_valid;
    assign packet_end=dut.encode.encoders.out_last;
    assign qdata=dut.encode.encoders.out_data;
    assign lane_fault=dut.encode.encoders.error;
    assign in_wait=dut.input_valid && !dut.input_ready;
    assign in_fire=dut.input_take;
    assign in_last=dut.input_last;
    assign sink_fire=dut.encode.encoders.accept;
    assign sink_last=dut.encode.encoders.host_last;
    assign ring_wait=dut.encode.encoders.host_valid && !dut.encode.encoders.host_ready;
endmodule
