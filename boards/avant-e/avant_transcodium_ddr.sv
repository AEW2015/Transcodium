// SPDX-License-Identifier: 0BSD
module avant_transcodium_ddr #(
    parameter bit NATURAL_CODEC = 0, PRORES_AVC_STREAM = 0, PRORES_PARALLEL_PASSES = 0, PRORES_DIRECT_SUM = PRORES_PARALLEL_PASSES, PRORES_EARLY_SCALE = PRORES_DIRECT_SUM, PRORES_CODEC = PRORES_EARLY_SCALE
) (
    input wire clk125, reset_n, ddr_refclk,
    input wire ft601_clk, ft601_rxf_n, ft601_txe_n,
    inout wire [31:0] ft601_data,
    inout wire [3:0] ft601_be,
    output wire ft601_oe_n, ft601_rd_n, ft601_wr_n, ft601_siwu_n, ft601_reset_n,
    output wire [5:0] lpddr4_ca,
    output wire [1:0] lpddr4_clk,
    output wire lpddr4_cke, lpddr4_cs, lpddr4_reset_n,
    inout wire [31:0] lpddr4_dq,
    inout wire [3:0] lpddr4_dqs, lpddr4_dmi
);
    (* syn_keep = 1 *) wire sys_clk;
    wire pll_locked, ddr_locked, init_done, training_error;
    wire reset_request = !reset_n || !pll_locked;
    (* syn_preserve = 1, async_reg = "true" *) reg [2:0] sys_reset = '1, usb_reset = '1;
    always @(posedge sys_clk or posedge reset_request)
        if (reset_request) sys_reset <= '1;
        else sys_reset <= {sys_reset[1:0], 1'b0};
    always @(posedge ft601_clk or posedge reset_request)
        if (reset_request) usb_reset <= '1;
        else usb_reset <= {usb_reset[1:0], 1'b0};
    wire rst = sys_reset[2];
    wire ft_reset = usb_reset[2];

    avant_pll sys_pll(.clki_i(clk125), .rstn_i(reset_n), .clkop_o(sys_clk), .clkos_o(), .lock_o(pll_locked));
    assign ft601_reset_n = reset_n;
    assign ft601_siwu_n = 1'b1;

    wire ft_rx_v, ft_rx_r, ft_tx_v, ft_tx_r, ft_tx_last;
    wire [31:0] ft_rx_data, ft_tx_data;
    wire [3:0] ft_rx_be;
    ft601_bridge phy (
        .clk(ft601_clk), .reset_n(!ft_reset), .rxf_n(ft601_rxf_n), .txe_n(ft601_txe_n),
        .data(ft601_data), .be(ft601_be), .oe_n(ft601_oe_n), .rd_n(ft601_rd_n), .wr_n(ft601_wr_n),
        .bus_released(), .rx_valid(ft_rx_v), .rx_ready(ft_rx_r), .rx_data(ft_rx_data), .rx_be(ft_rx_be),
        .tx_valid(ft_tx_v), .tx_ready(ft_tx_r), .tx_data(ft_tx_data), .tx_last(ft_tx_last),
        .rx_gray(), .tx_gray(), .diag_state(), .diag_count(), .diag_packets(), .level_gray()
    );

    wire rx_valid, rx_ready, tx_valid, tx_ready, tx_last;
    wire [31:0] rx_data, tx_data;
    wire [3:0] rx_be;
    avant_usb_mailbox #(.WIDTH(36)) usb_receive (
        .wclk(ft601_clk), .wrst(ft_reset), .wvalid(ft_rx_v), .wready(ft_rx_r), .wdata({ft_rx_be, ft_rx_data}),
        .rclk(sys_clk), .rrst(rst), .rvalid(rx_valid), .rready(rx_ready), .rdata({rx_be, rx_data})
    );
    avant_usb_mailbox #(.WIDTH(33)) usb_transmit (
        .wclk(sys_clk), .wrst(rst), .wvalid(tx_valid), .wready(tx_ready), .wdata({tx_last, tx_data}),
        .rclk(ft601_clk), .rrst(ft_reset), .rvalid(ft_tx_v), .rready(ft_tx_r), .rdata({ft_tx_last, ft_tx_data})
    );

    (* syn_preserve = 1, async_reg = "true" *) reg [2:0] memory_meta, memory_sync;
    always @(posedge sys_clk) begin
        if (rst) begin
            memory_meta <= 0;
            memory_sync <= 0;
        end else begin
            memory_meta <= {training_error, init_done, ddr_locked};
            memory_sync <= memory_meta;
        end
    end

    // The archived mc_1200 requires these APB writes after its PHY PLL locks.
    typedef enum logic [2:0] {WAIT_PLL, SETUP_TRAIN, WRITE_TRAIN, SETUP_START, WRITE_START, STARTED, FAILED} init_t;
    init_t init_state;
    wire apb_ready, apb_error;
    wire apb_select = init_state inside {SETUP_TRAIN, WRITE_TRAIN, SETUP_START, WRITE_START};
    wire apb_enable = init_state inside {WRITE_TRAIN, WRITE_START};
    wire apb_start = init_state inside {SETUP_START, WRITE_START};
    always @(posedge sys_clk) begin
        if (rst) init_state <= WAIT_PLL;
        else case (init_state)
            WAIT_PLL: if (memory_sync[0]) init_state <= SETUP_TRAIN;
            SETUP_TRAIN: init_state <= WRITE_TRAIN;
            WRITE_TRAIN: if (apb_ready) init_state <= apb_error ? FAILED : SETUP_START;
            SETUP_START: init_state <= WRITE_START;
            WRITE_START: if (apb_ready) init_state <= apb_error ? FAILED : STARTED;
            default: ;
        endcase
    end
    wire memory_ready = init_state == STARTED && memory_sync == 3'b011;
    wire [31:0] memory_status = {16'h4452, 9'b0, init_state, memory_sync, memory_ready};

    wire flush, s_valid, s_last, s_ready, byte_valid, byte_ready, done_valid, done_ready;
    wire [7:0] s_data, byte_data, status;
    wire [159:0] perf;
    wire four_beats;
    localparam bit NATURAL_PIPELINE = NATURAL_CODEC || PRORES_CODEC;
    wire stream_reset_done, stream_error, stream_last;
    if (PRORES_AVC_STREAM) begin : stream_reply
        avant_stream_mailbox #(.ROUTE(32'h31435641)) mailbox ( // AVC1
            .clk(sys_clk), .rst, .rx_valid, .rx_ready, .rx_data, .rx_be,
            .tx_valid, .tx_ready, .tx_data, .tx_last, .codec_online(memory_ready),
            .codec_reset(flush), .codec_reset_done(stream_reset_done), .codec_error(stream_error),
            .s_valid, .s_last, .s_data, .s_ready,
            .m_valid(byte_valid), .m_last(stream_last), .m_data(byte_data), .m_ready(byte_ready),
            .profile_fault_latched(1'b0)
        );
    end else begin : fixed_reply
        avant_codec_protocol #(
            .EXTERNAL_CODEC(1), .BURST_CONTROL(!NATURAL_PIPELINE), .PRORES_CODEC(PRORES_CODEC),
            .MAX_INPUT_BYTES(NATURAL_PIPELINE ? 196608 : 65535),
            .RESPONSE_WORDS(NATURAL_PIPELINE ? 4096 : 2048),
            .TIMEOUT_BITS(NATURAL_PIPELINE ? 26 : 24)
        ) protocol (
            .clk(sys_clk), .rst, .rx_valid, .rx_ready, .rx_data, .rx_be, .tx_valid, .tx_ready, .tx_data, .tx_last,
            .memory_ready, .memory_status, .ext_flush(flush), .ext_input_valid(s_valid), .ext_input_last(s_last),
            .ext_input_byte(s_data), .ext_input_ready(s_ready), .ext_output_valid(byte_valid),
            .ext_output_byte(byte_data), .ext_output_ready(byte_ready), .ext_done_valid(done_valid),
            .ext_status(status), .ext_perf(perf), .four_beats, .ext_done_ready(done_ready)
        );
    end

    wire arvalid, arready, rvalid, rlast, rready, awvalid, awready, wvalid, wready, wlast, bvalid, bready;
    wire [32:0] araddr, awaddr;
    wire [7:0] arlen, awlen;
    wire [2:0] arsize, awsize;
    wire [1:0] arburst, awburst, rresp, bresp;
    wire [3:0] arqos, awqos, rid, bid;
    wire [6:0] arid, awid;
    wire [255:0] rdata, wdata;
    wire [31:0] wstrb;

    if (PRORES_AVC_STREAM) begin : prores_avc_path
        wire [63:0] full_araddr, full_awaddr;
        assign araddr = full_araddr[32:0];
        assign awaddr = full_awaddr[32:0];
        assign arid = 0;
        assign awid = 0;
        assign arqos = 0;
        assign awqos = 0;
        prores_transcode_axi #(
            .FRAME_BASE(0), .DIRECT_STREAM(1), .READ_CLEAR(0), .PARALLEL_PASSES(1), .AVC_PCM_OUTPUT(1)
        ) codec (
            .clk(sys_clk), .reset(rst), .soft_reset(flush), .soft_reset_done(stream_reset_done),
            .in_valid(s_valid), .in_last(s_last), .in_data(s_data), .in_ready(s_ready),
            .picture_committed(), .decoder_status_code(), .decoder_diagnostics(), .error(stream_error),
            .byte_valid, .byte_ready, .byte_data, .byte_last(stream_last), .keyframe(),
            .decoded_accept(), .decoded_data(), .scaled_accept(), .scaled_data(),
            .arvalid, .arready, .araddr(full_araddr), .arlen, .arsize, .arburst, .rvalid, .rlast, .rready, .rresp, .rdata,
            .awvalid, .awready, .awaddr(full_awaddr), .awlen, .awsize, .awburst, .wvalid, .wready, .wdata, .wstrb, .wlast,
            .bvalid, .bready, .bresp
        );
    end else if (NATURAL_PIPELINE) begin : natural_path
        assign arid = 0;
        assign awid = 0;
        assign arqos = 0;
        assign awqos = 0;
        avant_natural_codec #(.PRORES_CODEC(PRORES_CODEC), .PRORES_EARLY_SCALE(PRORES_EARLY_SCALE),
            .PRORES_DIRECT_SUM(PRORES_DIRECT_SUM), .PRORES_PARALLEL_PASSES(PRORES_PARALLEL_PASSES)) transcoder (
            .clk(sys_clk), .rst, .flush, .s_valid, .s_last, .s_data, .s_ready,
            .byte_valid, .byte_ready, .byte_data, .done_valid, .done_ready, .status, .perf,
            .decoded_accept(), .decoded_data(),
            .arvalid, .arready, .araddr, .arlen, .arsize, .arburst, .rvalid, .rlast, .rready, .rresp, .rdata,
            .awvalid, .awready, .awaddr, .awlen, .awsize, .awburst, .wvalid, .wready, .wdata, .wstrb, .wlast,
            .bvalid, .bready, .bresp
        );
    end else begin : synthetic_path
    uhd_ddr_transcode #(.BASE0(33'h0), .BASE1(33'h01000000), .WRITE_BURSTS(1), .PROFILE(1)) transcoder (
        .clk(sys_clk), .rst, .flush, .memory_ready, .four_beats, .perf, .s_valid, .s_last, .s_data, .s_ready,
        .byte_valid, .byte_last(), .byte_data, .byte_ready, .done_valid, .done_ready, .status,
        .recon_sb(9'd0), .recon_y(), .recon_u(), .recon_v(),
        .decoded_fire(), .scaled_fire(), .decoded_addr(), .decoded_pixels(), .scaled_pixel(),
        .observed_ref_fire(), .observed_ref_wait(), .observed_write_wait(), .observed_ref_sample(),
        .reference_valid(), .committed_bank(), .recovery_required(), .bus_idle(),
        .writes_accepted(), .reads_returned(), .writes_retired(), .commits(),
        .arvalid, .arready, .araddr, .arid, .arlen, .arsize, .arburst, .arlock(), .arqos, .arprot(), .aruser(),
        .rvalid, .rlast, .rready, .rresp, .rid({3'b0, rid}), .rdata,
        .awvalid, .awready, .awaddr, .awid, .awlen, .awsize, .awburst, .awlock(), .awqos, .awprot(), .awuser(),
        .wvalid, .wready, .wdata, .wstrb, .wlast, .bvalid, .bready, .bresp, .bid({3'b0, bid})
    );
    end

    mc_1200 memory (
        .pll_refclk_i(ddr_refclk), .pll_rst_n_i(reset_n), .rst_n_i(reset_n),
        .aclk_i(sys_clk), .areset_n_i(!rst), .pclk_i(sys_clk), .preset_n_i(!rst),
        .pll_lock_o(ddr_locked), .sclk_o(), .irq_o(), .init_done_o(init_done), .trn_err_o(training_error),
        .axi_arvalid_i(arvalid), .axi_arid_i(arid[3:0]), .axi_arlen_i(arlen), .axi_arburst_i(arburst),
        .axi_araddr_i(araddr[31:0]), .axi_arqos_i(arqos), .axi_arsize_i(arsize), .axi_arready_o(arready),
        .axi_rdata_o(rdata), .axi_rresp_o(rresp), .axi_rid_o(rid), .axi_rvalid_o(rvalid),
        .axi_rlast_o(rlast), .axi_rready_i(rready),
        .axi_awvalid_i(awvalid), .axi_awid_i(awid[3:0]), .axi_awlen_i(awlen), .axi_awburst_i(awburst),
        .axi_awaddr_i(awaddr[31:0]), .axi_awqos_i(awqos), .axi_awsize_i(awsize), .axi_awready_o(awready),
        .axi_wvalid_i(wvalid), .axi_wdata_i(wdata), .axi_wstrb_i(wstrb), .axi_wlast_i(wlast), .axi_wready_o(wready),
        .axi_bvalid_o(bvalid), .axi_bready_i(bready), .axi_bresp_o(bresp), .axi_bid_o(bid),
        .apb_penable_i(apb_enable), .apb_psel_i(apb_select), .apb_pwrite_i(1'b1),
        .apb_paddr_i(apb_start ? 12'h204 : 12'h220), .apb_pwdata_i(apb_start ? 32'h1 : 32'h3df),
        .apb_pready_o(apb_ready), .apb_pslverr_o(apb_error), .apb_prdata_o(),
        .ddr_ck_o(lpddr4_clk), .ddr_cke_o(lpddr4_cke), .ddr_cs_o(lpddr4_cs), .ddr_ca_o(lpddr4_ca),
        .ddr_reset_n_o(lpddr4_reset_n), .ddr_dq_io(lpddr4_dq), .ddr_dqs_io(lpddr4_dqs), .ddr_dmi_io(lpddr4_dmi)
    );
endmodule
