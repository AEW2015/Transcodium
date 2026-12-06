// SPDX-License-Identifier: MIT
module gts_dma_application (
    input wire clk, rst, cfg_clk, cfg_rst, link_up,
    input wire shadow_valid,
    input wire [39:0] shadow_data,
    input wire credit_valid,
    input wire [18:0] credit_data,
    input wire [127:0] rx_data,
    input wire [15:0] rx_keep,
    input wire rx_valid, rx_last,
    output wire rx_ready,
    output wire [127:0] tx_data,
    output wire [15:0] tx_keep,
    output wire tx_valid, tx_last,
    input wire tx_ready,
    output wire busy, done, bad_data, bad_tlp
);
    wire [127:0] buffered_data;
    wire [15:0] buffered_keep;
    wire buffered_valid, buffered_last, buffered_ready, synced_shadow_valid;
    wire [39:0] synced_shadow_data;
    gts_shadow_bridge u_shadow (
        .src_clk(cfg_clk), .src_rst(cfg_rst), .shadow_valid(shadow_valid), .shadow_data(shadow_data),
        .dst_clk(clk), .dst_rst(rst), .out_valid(synced_shadow_valid), .out_data(synced_shadow_data)
    );
    gts_axis_rx_buffer u_rx_buffer (
        .clk(clk), .rst(rst), .in_data(rx_data), .in_keep(rx_keep),
        .in_last(rx_last), .in_valid(rx_valid), .in_ready(rx_ready),
        .out_data(buffered_data), .out_keep(buffered_keep), .out_last(buffered_last),
        .out_valid(buffered_valid), .out_ready(buffered_ready)
    );
    gts_dma_bench u_engine (
        .clk(clk), .rst(rst), .link_up(link_up),
        .shadow_valid(synced_shadow_valid), .shadow_data(synced_shadow_data),
        .credit_valid(credit_valid), .credit_data(credit_data),
        .rx_data(buffered_data), .rx_keep(buffered_keep), .rx_valid(buffered_valid),
        .rx_last(buffered_last), .rx_ready(buffered_ready),
        .tx_data(tx_data), .tx_keep(tx_keep), .tx_valid(tx_valid), .tx_last(tx_last), .tx_ready(tx_ready),
        .busy(busy), .done(done), .bad_data(bad_data), .bad_tlp(bad_tlp)
    );
endmodule
