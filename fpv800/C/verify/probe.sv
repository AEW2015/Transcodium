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
    output wire         rd_valid, rd_ready, wr_valid, wr_ready
);
    dma_bench_wide dut (.*);
    assign rd_data  = dut.encode.encoders.rd_data;
    assign rd_valid = dut.encode.encoders.rd_valid;
    assign rd_ready = dut.encode.encoders.rd_ready;
    assign wr_data  = dut.encode.encoders.wr_data;
    assign wr_valid = dut.encode.encoders.wr_valid;
    assign wr_ready = dut.encode.encoders.wr_ready;
endmodule
