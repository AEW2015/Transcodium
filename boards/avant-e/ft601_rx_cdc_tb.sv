`timescale 1ns/1ps
// SPDX-License-Identifier: 0BSD
module ft601_rx_cdc_tb #(
    parameter bit FAST_RX = 0,
    parameter bit REGISTER_OUTPUT = 0
) (
    input wire ft_clk, sys_clk, ft_reset_n, sys_reset_n,
    input wire source_valid,
    input wire [31:0] source_word,
    input wire [3:0] source_be,
    output wire source_ready,
    input wire sink_ready,
    output wire sink_valid,
    output wire [31:0] sink_word,
    output wire [3:0] sink_be
);
    tri [31:0] ft_data;
    tri [3:0] ft_be;
    wire oe_n, rd_n;
    wire rx_valid, rx_ready;
    wire [31:0] rx_data;
    wire [3:0] rx_be;
    assign ft_data = source_valid && !oe_n ? source_word : 32'bz;
    assign ft_be = source_valid && !oe_n ? source_be : 4'bz;
    assign source_ready = !rd_n && !oe_n;

    ft601_bridge phy (
        .clk(ft_clk), .reset_n(ft_reset_n), .rxf_n(!source_valid), .txe_n(1'b1),
        .data(ft_data), .be(ft_be), .oe_n, .rd_n, .wr_n(), .bus_released(),
        .rx_valid, .rx_ready, .rx_data, .rx_be,
        .tx_valid(1'b0), .tx_ready(), .tx_data(32'd0), .tx_last(1'b0),
        .rx_gray(), .tx_gray(), .diag_state(), .diag_count(), .diag_packets(), .level_gray()
    );
    if (FAST_RX) begin : fifo_rx
        avant_usb_rx_fifo #(.WIDTH(36), .REGISTER_OUTPUT(REGISTER_OUTPUT)) cdc (
            .wclk(ft_clk), .wrst(!ft_reset_n), .wvalid(rx_valid), .wready(rx_ready),
            .wdata({rx_be, rx_data}), .rclk(sys_clk), .rrst(!sys_reset_n), .rvalid(sink_valid),
            .rready(sink_ready), .rdata({sink_be, sink_word})
        );
    end else begin : mailbox_rx
        avant_usb_mailbox #(.WIDTH(36)) cdc (
            .wclk(ft_clk), .wrst(!ft_reset_n), .wvalid(rx_valid), .wready(rx_ready),
            .wdata({rx_be, rx_data}), .rclk(sys_clk), .rrst(!sys_reset_n), .rvalid(sink_valid),
            .rready(sink_ready), .rdata({sink_be, sink_word})
        );
    end
endmodule
