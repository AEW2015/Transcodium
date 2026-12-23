`timescale 1ns/1ps
// Preserve both genuine completers, including config waits and TX stalls.
module compare (
    input logic clk,axi_clk,rst_n,ddr_reset_n,
    input logic [255:0] snapshot,
    input logic [63:0] stamp,
    input logic probe,
    input logic [9:0] probe_addr,
    output logic [31:0] read0,read1,
    output logic [255:0] image0,image1,
    output logic pending,ready,
    input logic rx_valid,rx_sop,rx_eop,rx_bad,rx_bar0,
    input logic [1:0] rx_kind,
    input logic [31:0] rx_data,
    output logic rx_ready,
    input logic tx_ready,
    output logic tx_valid,tx_sop,tx_eop,
    output logic [31:0] tx_data,
    output logic [3:0] tx_parity,
    output logic cfg_valid,
    input logic cfg_ready,cfg_done,
    input logic [15:0] cfg_data,
    output logic bar_write,
    output logic [31:0] bar_write_data,
    output logic [9:0] address
);
    wire [9:0] addr0,addr1;
    wire [31:0] tx0,write0;
    wire rx0,v0,s0,e0,cfg0,we0,pending0,ready0;
    wire [3:0] parity0;
    assign address=addr1;
    test_old old_stats(.clk,.axi_clk,.rst_n,.ddr_reset_n,.snapshot,.stamp,
        .bar_addr(probe?probe_addr:addr0),.bar_read_data(read0),.latched(image0),.pending(pending0),.ready(ready0));
    test_new new_stats(.clk,.axi_clk,.rst_n,.ddr_reset_n,.snapshot,.stamp,
        .bar_addr(probe?probe_addr:addr1),.bar_read_data(read1),.latched(image1),.pending,.ready);
    dma_bar original(.clk,.rst_n,.rx_valid,.rx_sop,.rx_eop,.rx_bad,.rx_bar0,.rx_kind,.rx_data,
        .rx_ready(rx0),.tx_ready,.tx_valid(v0),.tx_sop(s0),.tx_eop(e0),.tx_data(tx0),.tx_parity(parity0),
        .cfg_valid(cfg0),.cfg_ready,.cfg_done,.cfg_data,.bar_addr(addr0),.bar_read_data(read0),
        .bar_write(we0),.bar_write_data(write0));
    dma_bar candidate(.clk,.rst_n,.rx_valid,.rx_sop,.rx_eop,.rx_bad,.rx_bar0,.rx_kind,.rx_data,
        .rx_ready,.tx_ready,.tx_valid,.tx_sop,.tx_eop,.tx_data,.tx_parity,
        .cfg_valid,.cfg_ready,.cfg_done,.cfg_data,.bar_addr(addr1),.bar_read_data(read1),
        .bar_write,.bar_write_data);
    always @(posedge clk) if (rst_n && !probe) begin
        if ({addr0,rx0,v0,cfg0,we0} !== {addr1,rx_ready,tx_valid,cfg_valid,bar_write})
            $fatal(1,"BAR handshake diverged");
        if (v0 && {s0,e0,tx0,parity0} !== {tx_sop,tx_eop,tx_data,tx_parity})
            $fatal(1,"BAR returned a different completion");
        if (we0 && write0 !== bar_write_data) $fatal(1,"different posted write");
    end
endmodule
