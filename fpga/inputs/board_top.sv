`define CENTER_DP13
`define SWITCH13
`define DIST10
`define SYNTHESIS
`define PIPE13
`define PRIMITIVE13
module bridge_top_x4 #(
    parameter integer WIDE_DMA = 1
) (
    input  wire       refclk_p, refclk_n,
    input  wire [3:0] rx_p, rx_n,
    output wire [3:0] tx_p, tx_n,
    input  wire [3:0] refret, rext,
    input  wire       osc_125, perst_n, button_reset_n,
    output wire [0:0] ddr_cke_o, ddr_cs_o,
    output wire ddr_reset_n_o,
    output wire       link_led_n
);
    wire  axi_arvalid;
    wire [3:0] axi_arid;
    wire [7:0] axi_arlen;
    wire [1:0] axi_arburst;
    wire [29:0] axi_araddr;
    wire [3:0] axi_arqos;
    wire [2:0] axi_arsize;
    wire  axi_arready;
    wire [255:0] axi_rdata;
    wire [1:0] axi_rresp;
    wire [3:0] axi_rid;
    wire  axi_rvalid;
    wire  axi_rlast;
    wire  axi_rready;
    wire  axi_awvalid;
    wire [3:0] axi_awid;
    wire [7:0] axi_awlen;
    wire [1:0] axi_awburst;
    wire [29:0] axi_awaddr;
    wire [3:0] axi_awqos;
    wire [2:0] axi_awsize;
    wire  axi_awready;
    wire  axi_wvalid;
    wire [255:0] axi_wdata;
    wire [31:0] axi_wstrb;
    wire  axi_wlast;
    wire  axi_wready;
    wire  axi_bvalid;
    wire  axi_bready;
    wire [1:0] axi_bresp;
    wire [3:0] axi_bid;
    wire ddr_app_reset_n,ddr_fault,axi_clk,apb_clk;
    wire ddr_reset_n=ddr_app_reset_n;
    wire ddr_trained=0;
    // Leave the unused DRAM reset asserted and the control signals inactive.
    assign ddr_reset_n_o=0;
    assign ddr_cke_o=0;
    assign ddr_cs_o=0;
    assign axi_arready=0;
    assign axi_awready=0;
    assign axi_wready=0;
    assign axi_rdata=0;
    assign axi_rresp=0;
    assign axi_rid=0;
    assign axi_rlast=0;
    assign axi_rvalid=0;
    assign axi_bvalid=0;
    assign axi_bresp=0;
    assign axi_bid=0;
    bridge_top #(.LANES(4), .WIDE_DMA(WIDE_DMA)) application (
        .refclk_p(refclk_p), .refclk_n(refclk_n), .rx_p(rx_p), .rx_n(rx_n),
        .tx_p(tx_p), .tx_n(tx_n), .refret(refret), .rext(rext),
        .osc_125(osc_125), .perst_n(perst_n), .button_reset_n(button_reset_n),
        .axi_clk, .apb_clk,
        .ddr_reset_n,
        .ddr_trained,
        .ddr_fault,
        .axi_arvalid,
        .axi_arid,
        .axi_arlen,
        .axi_arburst,
        .axi_araddr,
        .axi_arqos,
        .axi_arsize,
        .axi_arready,
        .axi_rdata,
        .axi_rresp,
        .axi_rid,
        .axi_rvalid,
        .axi_rlast,
        .axi_rready,
        .axi_awvalid,
        .axi_awid,
        .axi_awlen,
        .axi_awburst,
        .axi_awaddr,
        .axi_awqos,
        .axi_awsize,
        .axi_awready,
        .axi_wvalid,
        .axi_wdata,
        .axi_wstrb,
        .axi_wlast,
        .axi_wready,
        .axi_bvalid,
        .axi_bready,
        .axi_bresp,
        .axi_bid,
        .ddr_app_reset_n,
        .link_led_n(link_led_n)
    );
endmodule
