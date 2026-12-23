module bridge_top_x4 #(
    parameter integer WIDE_DMA = 1
) (
    input  wire       refclk_p, refclk_n,
    input  wire [3:0] rx_p, rx_n,
    output wire [3:0] tx_p, tx_n,
    input  wire [3:0] refret, rext,
    input  wire       osc_125, perst_n, button_reset_n,
    output wire       link_led_n
);
    bridge_top #(.LANES(4), .WIDE_DMA(WIDE_DMA)) application (
        .refclk_p(refclk_p), .refclk_n(refclk_n), .rx_p(rx_p), .rx_n(rx_n),
        .tx_p(tx_p), .tx_n(tx_n), .refret(refret), .rext(rext),
        .osc_125(osc_125), .perst_n(perst_n), .button_reset_n(button_reset_n),
        .link_led_n(link_led_n)
    );
endmodule
