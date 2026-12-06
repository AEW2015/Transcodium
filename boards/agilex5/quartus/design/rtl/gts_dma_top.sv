// Compact DMA benchmark shell, preserving the supported GTS clock/reset plumbing.
module gts_dma_top (
    input  wire clk_100m,
    input  wire pcie_refclk,
    input  wire perst_n,
    input  wire perst_aux_n,
    input  wire [3:0] pcie_rx_p,
    input  wire [3:0] pcie_rx_n,
    output wire [3:0] pcie_tx_p,
    output wire [3:0] pcie_tx_n,
    output wire led,
    input  wire         i_ddr4_comp1_refclk_p,
    output logic        o_ddr4_comp1_ck_p,
    output logic        o_ddr4_comp1_ck_n,
    output logic [16:0] o_ddr4_comp1_a,
    output logic        o_ddr4_comp1_act_n,
    output logic [1:0]  o_ddr4_comp1_ba,
    output logic [1:0]  o_ddr4_comp1_bg,
    output logic        o_ddr4_comp1_cke,
    output logic        o_ddr4_comp1_cs_n,
    output logic        o_ddr4_comp1_odt,
    output logic        o_ddr4_comp1_reset_n,
    output logic        o_ddr4_comp1_par,
    input  wire         i_ddr4_comp1_alert_n,
    inout  wire [3:0]   io_ddr4_comp1_dqs_p,
    inout  wire [3:0]   io_ddr4_comp1_dqs_n,
    inout  wire [31:0]  io_ddr4_comp1_dq,
    input  wire         i_ddr4_comp1_rzq
);
    wire ninit_done, syspll_clk, syspll_locked, flux_clk;
    wire coreclk, pin_perst_status_n, reset_status_n, link_up;
    wire axi_st_reset_n, axi_lite_reset_n, cold_reset_n, warm_reset_n;
    wire cold_ack_n, warm_ack_n, reset_req, reset_ready;
    wire initiate_warm_reset, initiate_reset_ready;
    wire init_done_core, dl_up;
    wire [127:0] rx_data, tx_data;
    wire [15:0] rx_keep, tx_keep;
    wire rx_valid, rx_last, rx_ready, tx_valid, tx_last, tx_ready;
    wire crdt_valid, shadow_valid;
    wire [18:0] crdt_data;
    wire [39:0] shadow_data;
    wire busy, done, bad_data, bad_tlp;
    wire codec_flush;
    wire codec_s_valid;
    wire codec_s_last;
    wire [7:0] codec_s_data;
    wire codec_s_ready;
    wire codec_byte_valid;
    wire codec_byte_last;
    wire [7:0] codec_byte_data;
    wire codec_byte_ready;
    wire codec_done_valid;
    wire codec_done_ready;
    wire [7:0] codec_done_status;
    wire [3:0] codec_stats_index;
    wire [31:0] codec_stats_value;
    bank2b_axi::request_t dma_request;
    bank2b_axi::response_t dma_response;
    wire dma_mode_requested, dma_memory_idle, dma_memory_active;
    wire dma_memory_ready, dma_memory_clk, dma_memory_reset;
    wire stage_command_valid;
    wire stage_command_ready;
    wire [23:0] stage_input_offset;
    wire [23:0] stage_output_offset;
    wire [23:0] stage_input_bytes;
    wire stage_done_valid;
    wire stage_done_ready;
    wire [7:0] stage_done_status;
    wire [16:0] stage_output_bytes;
    wire stage_flush;
    wire stage_backend_idle, stage_input_is_prores;
    wire codec_release_valid, codec_release_ready, codec_release_done_valid, codec_release_done_ok;
    wire codec_release_done_ready;
    wire [23:0] codec_release_offset;
    gts_codec_transport #(.MANAGE_MEMORY_OWNER(1'b1),.PACKED_EGRESS(1'b1)) u_application (
        .clk(coreclk), .rst(~axi_st_reset_n), .cfg_clk(clk_100m), .cfg_rst(~axi_lite_reset_n),
        .link_up(link_up && dl_up), .shadow_valid(shadow_valid), .shadow_data(shadow_data),
        .credit_valid(crdt_valid), .credit_data(crdt_data),
        .rx_data(rx_data), .rx_keep(rx_keep), .rx_valid(rx_valid), .rx_last(rx_last), .rx_ready(rx_ready),
        .tx_data(tx_data), .tx_keep(tx_keep), .tx_valid(tx_valid), .tx_last(tx_last), .tx_ready(tx_ready),
        .busy(busy), .done(done), .bad_data(bad_data), .bad_tlp(bad_tlp),
        .codec_flush,
        .codec_s_valid,
        .codec_s_last,
        .codec_s_data,
        .codec_s_ready,
        .codec_byte_valid,
        .codec_byte_last,
        .codec_byte_data,
        .codec_byte_ready,
        .codec_done_valid,
        .codec_done_ready,
        .codec_done_status,
        .codec_stats_index,
        .codec_stats_value,
        .requester_id(16'h0100),
        .discarded_completion(),
        .memory_clk(dma_memory_clk),
        .memory_reset(dma_memory_reset),
        .memory_ready(dma_memory_ready),
        .memory_idle(dma_memory_idle),
        .dma_memory_active,
        .dma_mode_requested,
        .requester_idle(),
        .recovery_required(),
        .quarantine_fault(),
        .araddr(dma_request.ar.addr),
        .arid(dma_request.ar.id),
        .arlen(dma_request.ar.len),
        .arsize(dma_request.ar.size),
        .arburst(dma_request.ar.burst),
        .arlock(dma_request.ar.lock),
        .arqos(dma_request.ar.qos),
        .arprot(dma_request.ar.prot),
        .arvalid(dma_request.ar.valid),
        .aruser(dma_request.ar.user_bits),
        .awaddr(dma_request.aw.addr),
        .awid(dma_request.aw.id),
        .awlen(dma_request.aw.len),
        .awsize(dma_request.aw.size),
        .awburst(dma_request.aw.burst),
        .awlock(dma_request.aw.lock),
        .awqos(dma_request.aw.qos),
        .awprot(dma_request.aw.prot),
        .awvalid(dma_request.aw.valid),
        .awuser(dma_request.aw.user_bits),
        .rready(dma_request.rready),
        .wvalid(dma_request.wvalid),
        .wlast(dma_request.wlast),
        .bready(dma_request.bready),
        .wdata(dma_request.wdata),
        .wstrb(dma_request.wstrb),
        .arready(dma_response.arready),
        .awready(dma_response.awready),
        .wready(dma_response.wready),
        .rvalid(dma_response.rvalid),
        .rlast(dma_response.rlast),
        .bvalid(dma_response.bvalid),
        .rresp(dma_response.rresp),
        .bresp(dma_response.bresp),
        .rid(dma_response.rid),
        .bid(dma_response.bid),
        .rdata(dma_response.rdata),
        .stage_command_valid,
        .stage_command_ready,
        .stage_input_offset,
        .stage_output_offset,
        .stage_input_bytes,
        .stage_done_valid,
        .stage_done_ready,
        .stage_done_status,
        .stage_output_bytes,
        .stage_flush,
        .stage_backend_idle,
        .stage_input_is_prores,
        .codec_release_valid,.codec_release_ready,.codec_release_offset,
        .codec_release_done_valid,.codec_release_done_ok,.codec_release_done_ready
    );

    es_bank2b_codec #(.ENABLE_DMA(1'b1),.DATA_BYTES(8)) u_bank2b (
        .clk(clk_100m),
        .hardware_rst(ninit_done),
        .flush(codec_flush),
        .s_valid(codec_s_valid),
        .s_last(codec_s_last),
        .s_data(codec_s_data),
        .s_ready(codec_s_ready),
        .byte_valid(codec_byte_valid),
        .byte_last(codec_byte_last),
        .byte_data(codec_byte_data),
        .byte_ready(codec_byte_ready),
        .done_valid(codec_done_valid),
        .done_ready(codec_done_ready),
        .status(codec_done_status),
        .stats_index(codec_stats_index),
        .stats_value(codec_stats_value),
        .i_ddr4_comp1_refclk_p,
        .o_ddr4_comp1_ck_p,
        .o_ddr4_comp1_ck_n,
        .o_ddr4_comp1_a,
        .o_ddr4_comp1_act_n,
        .o_ddr4_comp1_ba,
        .o_ddr4_comp1_bg,
        .o_ddr4_comp1_cke,
        .o_ddr4_comp1_cs_n,
        .o_ddr4_comp1_odt,
        .o_ddr4_comp1_reset_n,
        .o_ddr4_comp1_par,
        .i_ddr4_comp1_alert_n,
        .io_ddr4_comp1_dqs_p,
        .io_ddr4_comp1_dqs_n,
        .io_ddr4_comp1_dq,
        .i_ddr4_comp1_rzq,
        .memory_ready(),
        .reference_valid(),
        .committed_bank(),
        .recovery_required(),
        .bus_idle(),
        .writes_accepted(),
        .reads_returned(),
        .writes_retired(),
        .commits(),
        .dma_mode_requested,
        .dma_memory_idle,
        .dma_memory_active,
        .dma_memory_ready,
        .dma_memory_clk,
        .dma_memory_reset,
        .dma_request,
        .dma_response,
        .stage_command_valid,
        .stage_command_ready,
        .stage_input_offset,
        .stage_output_offset,
        .stage_input_bytes,
        .stage_done_valid,
        .stage_done_ready,
        .stage_done_status,
        .stage_output_bytes,
        .stage_flush,
        .stage_backend_idle,
        .stage_input_is_prores,
        .codec_release_valid,.codec_release_ready,.codec_release_offset,
        .codec_release_done_valid,.codec_release_done_ok,.codec_release_done_ready
    );

    reset_release u_reset_release (.ninit_done(ninit_done));
    pcie_syspll u_syspll (
        .i_refclk(pcie_refclk), .o_syspll_c0(syspll_clk),
        .o_pll_lock(syspll_locked)
    );
    pcie_srcss u_srcss (.o_pma_cu_clk(flux_clk));

    // The reset sequencer also samples initialization as synchronous data.
    // Keep raw ninit_done at the HIP, but synchronize its release for u_reset.
    fim_resync #(.SYNC_CHAIN_LENGTH(3), .WIDTH(1), .INIT_VALUE(0), .NO_CUT(0))
        u_init_sync (.clk(coreclk), .reset(ninit_done),
                     .d(1'b1), .q(init_done_core));

    // Preserve the vendor's cold/warm reset request/acknowledge sequencing.
    rst_ctrl u_reset (
        .clk_sys(coreclk), .clk_100m(clk_100m),
        .pll_locked(syspll_locked), .pcie_reset_status(~reset_status_n),
        .pcie_cold_rst_ack_n(cold_ack_n), .pcie_warm_rst_ack_n(warm_ack_n),
        .pin_perst_n(pin_perst_status_n), .ninit_done(~init_done_core),
        .rst_n_sys(axi_st_reset_n), .rst_n_100m(axi_lite_reset_n),
        .pwr_good_n(), .pcie_cold_rst_n(cold_reset_n),
        .pcie_warm_rst_n(warm_reset_n), .subsystem_rst_req(reset_req),
        .subsystem_rst_rdy(reset_ready),
        .initiate_warmrst_req(initiate_warm_reset),
        .initiate_rst_req_rdy(initiate_reset_ready)
    );

    pcie_hip u_pcie (
        .refclk0(pcie_refclk),
        .p0_i_syspll_c0_clk(syspll_clk),
        .p0_i_ss_vccl_syspll_locked(syspll_locked), .i_flux_clk(flux_clk),
        .rx_p_in0(pcie_rx_p[0]), .rx_n_in0(pcie_rx_n[0]),
        .tx_p_out0(pcie_tx_p[0]), .tx_n_out0(pcie_tx_n[0]),
        .rx_p_in1(pcie_rx_p[1]), .rx_n_in1(pcie_rx_n[1]),
        .tx_p_out1(pcie_tx_p[1]), .tx_n_out1(pcie_tx_n[1]),
        .rx_p_in2(pcie_rx_p[2]), .rx_n_in2(pcie_rx_n[2]),
        .tx_p_out2(pcie_tx_p[2]), .tx_n_out2(pcie_tx_n[2]),
        .rx_p_in3(pcie_rx_p[3]), .rx_n_in3(pcie_rx_n[3]),
        .tx_p_out3(pcie_tx_p[3]), .tx_n_out3(pcie_tx_n[3]),
        // ES silicon combines these in a hard OR gate. Preserve both kit
        // inputs and pulldowns; tying either input high would mask PERST#.
        .p0_pin_perst_n_i(perst_n), .p0_pin_perst_n_1_i(perst_aux_n),
        .p0_coreclkout_hip_toapp(coreclk),
        .p0_pin_perst_n(pin_perst_status_n), .p0_reset_status_n(reset_status_n),
        .ninit_done(ninit_done),
        .p0_axi_st_clk(coreclk), .p0_axi_lite_clk(clk_100m),
        .p0_axi_st_areset_n(axi_st_reset_n),
        .p0_axi_lite_areset_n(axi_lite_reset_n),
        .p0_subsystem_cold_rst_n(cold_reset_n),
        .p0_subsystem_warm_rst_n(warm_reset_n),
        .p0_subsystem_cold_rst_ack_n(cold_ack_n),
        .p0_subsystem_warm_rst_ack_n(warm_ack_n),
        .p0_subsystem_rst_req(reset_req), .p0_subsystem_rst_rdy(reset_ready),
        .p0_initiate_warmrst_req(initiate_warm_reset),
        .p0_initiate_rst_req_rdy(initiate_reset_ready),

        // Native packet stream: two inline header beats, followed by payload.
        .p0_app_ss_st_rx_tready(rx_ready), .p0_app_ss_st_rx_tuser_halt(3'b000),
        .p0_ss_app_st_rx_tvalid(rx_valid), .p0_ss_app_st_rx_tdata(rx_data),
        .p0_ss_app_st_rx_tkeep(rx_keep), .p0_ss_app_st_rx_tlast(rx_last),
        .p0_app_ss_st_tx_tvalid(tx_valid), .p0_app_ss_st_tx_tdata(tx_data),
        .p0_app_ss_st_tx_tkeep(tx_keep), .p0_app_ss_st_tx_tlast(tx_last),
        .p0_ss_app_st_tx_tready(tx_ready),
        .p0_ss_app_st_txcrdt_tvalid(crdt_valid), .p0_ss_app_st_txcrdt_tdata(crdt_data),

        // Local IP CSR interface is idle. PCIe configuration uses the hard IP.
        .p0_app_ss_lite_csr_awvalid(1'b0), .p0_app_ss_lite_csr_awaddr(20'b0),
        .p0_app_ss_lite_csr_wvalid(1'b0), .p0_app_ss_lite_csr_wdata(32'b0),
        .p0_app_ss_lite_csr_wstrb(4'b0), .p0_app_ss_lite_csr_bready(1'b1),
        .p0_app_ss_lite_csr_arvalid(1'b0), .p0_app_ss_lite_csr_araddr(20'b0),
        .p0_app_ss_lite_csr_rready(1'b1),
        .p0_ss_app_lite_csr_awready(), .p0_ss_app_lite_csr_wready(),
        .p0_ss_app_lite_csr_bvalid(), .p0_ss_app_lite_csr_bresp(),
        .p0_ss_app_lite_csr_arready(), .p0_ss_app_lite_csr_rvalid(),
        .p0_ss_app_lite_csr_rdata(), .p0_ss_app_lite_csr_rresp(),
        .p0_ss_app_serr(), .p0_ss_app_dlup(dl_up),
        .p0_ss_app_st_ctrlshadow_tvalid(shadow_valid),
        .p0_ss_app_st_ctrlshadow_tdata(shadow_data),
        .p0_ss_app_linkup(link_up), .p0_ss_app_ltssmstate()
    );

    // The Modular kit LED is active low.
    assign led = ~(link_up && !bad_tlp && !bad_data);
endmodule
