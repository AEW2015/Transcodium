`timescale 1ns/1ps
// SPDX-License-Identifier: 0BSD
module ft601_tx_cdc_tb #(
    parameter bit FAST_TX = 0,
    parameter bit REGISTER_OUTPUT = 0
) (
    input wire ft_clk, sys_clk, ft_reset_n, sys_reset_n,
    input wire source_valid, source_last,
    input wire [31:0] source_word,
    output wire source_ready,
    input wire sink_ready,
    output wire sink_valid,
    output wire [31:0] sink_word,
    output wire [3:0] sink_be
);
    tri [31:0] ft_data;
    tri [3:0] ft_be;
    wire wr_n;
    wire tx_valid, tx_ready, tx_last;
    wire [31:0] tx_word;
    assign sink_valid = !wr_n;
    assign sink_word = ft_data;
    assign sink_be = ft_be;

    ft601_bridge phy (
        .clk(ft_clk), .reset_n(ft_reset_n), .rxf_n(1'b1), .txe_n(!sink_ready),
        .data(ft_data), .be(ft_be), .oe_n(), .rd_n(), .wr_n, .bus_released(),
        .rx_valid(), .rx_ready(1'b0), .rx_data(), .rx_be(),
        .tx_valid, .tx_ready, .tx_data(tx_word), .tx_last,
        .rx_gray(), .tx_gray(), .diag_state(), .diag_count(), .diag_packets(), .level_gray()
    );

    if (FAST_TX) begin : fifo_tx
        avant_usb_rx_fifo #(.WIDTH(33), .REGISTER_OUTPUT(REGISTER_OUTPUT)) cdc (
            .wclk(sys_clk), .wrst(!sys_reset_n), .wvalid(source_valid), .wready(source_ready),
            .wdata({source_last, source_word}), .rclk(ft_clk), .rrst(!ft_reset_n), .rvalid(tx_valid),
            .rready(tx_ready), .rdata({tx_last, tx_word})
        );
    end else begin : mailbox_tx
        avant_usb_mailbox #(.WIDTH(33)) cdc (
            .wclk(sys_clk), .wrst(!sys_reset_n), .wvalid(source_valid), .wready(source_ready),
            .wdata({source_last, source_word}), .rclk(ft_clk), .rrst(!ft_reset_n), .rvalid(tx_valid),
            .rready(tx_ready), .rdata({tx_last, tx_word})
        );
    end
endmodule
