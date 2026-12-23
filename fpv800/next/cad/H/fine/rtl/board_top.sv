module bridge_top_x4 #(
    parameter integer WIDE_DMA = 1
) (
    input  wire       refclk_p, refclk_n,
    input  wire [3:0] rx_p, rx_n,
    output wire [3:0] tx_p, tx_n,
    input  wire [3:0] refret, rext,
    input  wire       osc_125, perst_n, button_reset_n,
    input wire ddr_100mhz_i,
    output wire [0:0] ddr_ck_o, ddr_cke_o, ddr_cs_o,
    output wire [5:0] ddr_ca_o,
    output wire ddr_reset_n_o,
    inout wire [31:0] ddr_dq_io,
    inout wire [3:0] ddr_dqs_io, ddr_dmi_io,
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
// Inserted into bridge_top_x4 so the vendor controller, PLL and clock paths
// retain the tester hierarchy. No AXI path to host DRAM exists.
    wire ddr_app_reset_n, ddr_fault;
    // PCIe LMMI already owns the only oscillator. The 83 1/3 MHz
    // application CLKOS2 also clocks the controller's asynchronous AXI
    // input. CLKOS drives APB at 62.5 MHz. The PHY keeps the AB19 PLL.
    wire axi_clk, apb_clk;
    wire controller_pll_lock, controller_sclk, controller_irq;
    wire controller_init_done, controller_trn_err;

    // Per-transfer LPC7 resets do not retrain memory. Dropping PERST,
    // endpoint application reset or the physical button resets the controller,
    // both FIFO ends and the AXI bridge. No sticky fault drives its own reset.
    wire board_reset_n = button_reset_n && perst_n && ddr_app_reset_n;
    (* async_reg="true", syn_preserve=1 *) logic [3:0] axi_rst_pipe, apb_rst_pipe, sclk_rst_pipe;
    always_ff @(posedge axi_clk or negedge board_reset_n)
        if (!board_reset_n) axi_rst_pipe <= 0;
        else axi_rst_pipe <= {axi_rst_pipe[2:0],1'b1};
    // One pair receives the 250 MHz reset at the APB clock. The
    // downstream fanout now has a full APB cycle for reset recovery.
    // Assertion propagates asynchronously even when PCLK is stopped.
    // Release waits for two APB edges here and four in the original pipe.
    (* async_reg="true", syn_preserve=1 *) logic [1:0] apb_rst_head;
    always_ff @(posedge apb_clk or negedge board_reset_n)
        if (!board_reset_n) apb_rst_head <= 0;
        else apb_rst_head <= {apb_rst_head[0],1'b1};
    wire apb_local_reset_n = apb_rst_head[1];
    always_ff @(posedge apb_clk or negedge apb_local_reset_n)
        if (!apb_local_reset_n) apb_rst_pipe <= 0;
        else apb_rst_pipe <= {apb_rst_pipe[2:0],1'b1};
    always_ff @(posedge controller_sclk or negedge board_reset_n)
        if (!board_reset_n) sclk_rst_pipe <= 0;
        else sclk_rst_pipe <= {sclk_rst_pipe[2:0],1'b1};
    // IPUG-02127-2.2 Table 4.1 requires 5 APB clocks after rst_n_i
    // before the first register access. The first two stages capture
    // release, then hold the APB sequencer a further six full cycles.
    wire ddr_reset_n = axi_rst_pipe[3];
    wire sclk_reset_n = sclk_rst_pipe[3];
    wire apb_reset_n = apb_rst_pipe[3];
    wire sequencer_release_n = apb_reset_n && sclk_reset_n;
    (* async_reg="true", syn_preserve=1 *) logic [7:0] seq_release;
    always_ff @(posedge apb_clk or negedge sequencer_release_n)
        if (!sequencer_release_n) seq_release <= 0;
        else seq_release <= {seq_release[6:0],1'b1};
    wire seq_reset_n = seq_release[7];

    wire apb_penable, apb_psel, apb_pwrite, apb_pready, apb_pslverr;
    wire [11:0] apb_paddr;
    wire [31:0] apb_pwdata, apb_prdata, apb_status;
    wire [7:0] apb_phase;
    wire apb_started, apb_error, apb_timeout;
    lpddr4_apb_init_debug u_apb_init_debug (
        .clk_i(apb_clk), .reset_n_i(seq_reset_n),
        .pll_lock_i(controller_pll_lock), .init_done_i(controller_init_done),
        .trn_err_i(controller_trn_err),
        .apb_penable_o(apb_penable), .apb_psel_o(apb_psel),
        .apb_pwrite_o(apb_pwrite), .apb_paddr_o(apb_paddr),
        .apb_pwdata_o(apb_pwdata), .apb_pready_i(apb_pready),
        .apb_pslverr_i(apb_pslverr), .apb_prdata_i(apb_prdata),
        .phase_o(apb_phase), .status_reg_o(apb_status),
        .int_status_reg_o(), .clk_change_reg_o(), .started_o(apb_started),
        .apb_error_o(apb_error), .timeout_o(apb_timeout));

    // Register the multi-bit APB predicate before synchronizing it. Require
    // all five training flags, no reported error, PLL lock and live init_done.
    logic apb_complete;
    always_ff @(posedge apb_clk or negedge apb_reset_n)
        if (!apb_reset_n) apb_complete <= 0;
        else apb_complete <= apb_started && apb_phase==8'h11 && !apb_error &&
             !apb_timeout && apb_status[4:0]==5'h1f && apb_status[11:8]==0;
    (* async_reg="true", syn_preserve=1 *) logic [2:0] axi_init_sync, axi_ctrl_pll_sync;
    (* async_reg="true", syn_preserve=1 *) logic [2:0] axi_trn_err_sync, axi_apb_sync;
    always_ff @(posedge axi_clk or negedge ddr_reset_n) begin
        if (!ddr_reset_n) begin
            axi_init_sync <= 0;
            axi_ctrl_pll_sync <= 0;
            axi_trn_err_sync <= 0;
            axi_apb_sync <= 0;
        end else begin
            axi_init_sync <= {axi_init_sync[1:0],controller_init_done};
            axi_ctrl_pll_sync <= {axi_ctrl_pll_sync[1:0],controller_pll_lock};
            axi_trn_err_sync <= {axi_trn_err_sync[1:0],controller_trn_err};
            axi_apb_sync <= {axi_apb_sync[1:0],apb_complete};
        end
    end
    wire ddr_trained = axi_init_sync[2] && axi_ctrl_pll_sync[2] &&
                       !axi_trn_err_sync[2] && axi_apb_sync[2];

    lpddr4_mc u_lpddr4_mc (
        .pll_refclk_i(ddr_100mhz_i), .pll_rst_n_i(board_reset_n),
        .areset_n_i(ddr_reset_n), .aclk_i(axi_clk),
        .rst_n_i(sclk_reset_n), .pclk_i(apb_clk), .preset_n_i(apb_reset_n),
        .pll_lock_o(controller_pll_lock), .sclk_o(controller_sclk), .irq_o(controller_irq),
        .init_done_o(controller_init_done), .trn_err_o(controller_trn_err),
        .apb_penable_i(apb_penable), .apb_psel_i(apb_psel), .apb_pwrite_i(apb_pwrite),
        .apb_paddr_i(apb_paddr), .apb_pwdata_i(apb_pwdata), .apb_pready_o(apb_pready),
        .apb_pslverr_o(apb_pslverr), .apb_prdata_o(apb_prdata),
        .axi_arvalid_i(axi_arvalid),
        .axi_arid_i(axi_arid),
        .axi_arlen_i(axi_arlen),
        .axi_arburst_i(axi_arburst),
        .axi_araddr_i(axi_araddr),
        .axi_arqos_i(axi_arqos),
        .axi_arsize_i(axi_arsize),
        .axi_arready_o(axi_arready),
        .axi_rdata_o(axi_rdata),
        .axi_rresp_o(axi_rresp),
        .axi_rid_o(axi_rid),
        .axi_rvalid_o(axi_rvalid),
        .axi_rlast_o(axi_rlast),
        .axi_rready_i(axi_rready),
        .axi_awvalid_i(axi_awvalid),
        .axi_awid_i(axi_awid),
        .axi_awlen_i(axi_awlen),
        .axi_awburst_i(axi_awburst),
        .axi_awaddr_i(axi_awaddr),
        .axi_awqos_i(axi_awqos),
        .axi_awsize_i(axi_awsize),
        .axi_awready_o(axi_awready),
        .axi_wvalid_i(axi_wvalid),
        .axi_wdata_i(axi_wdata),
        .axi_wstrb_i(axi_wstrb),
        .axi_wlast_i(axi_wlast),
        .axi_wready_o(axi_wready),
        .axi_bvalid_o(axi_bvalid),
        .axi_bready_i(axi_bready),
        .axi_bresp_o(axi_bresp),
        .axi_bid_o(axi_bid),
        .ddr_ck_o, .ddr_cke_o, .ddr_cs_o, .ddr_ca_o, .ddr_reset_n_o,
        .ddr_dq_io, .ddr_dqs_io, .ddr_dmi_io);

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
