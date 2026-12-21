module hawkeye_prores_av1_fit (
    input wire clk_125m,
    input wire pcie_refclk,
    input wire pcie_perst,
    input wire [7:0] pcie_rx,
    output wire [7:0] pcie_tx,
    input wire sfp_rd_b,
    input wire sfp_rd_c,
    output wire sfp_td_b,
    output wire sfp_td_c,
    input wire sfp_mod_abs_b,
    input wire sfp_mod_abs_c,
    input wire sfp_rx_los_b,
    input wire sfp_rx_los_c,
    input wire sfp_tx_fault_b,
    input wire sfp_tx_fault_c,
    output wire sfp_tx_disable_b,
    output wire sfp_tx_disable_c,
    input wire Gck0,
    inout wire clock_scl,
    inout wire clock_sda,
    input wire a_memory_ref_clock,
    output wire a_clock_feedback,
    input wire a_bank_b_emif_oct_oct_rzqin,
    output wire [0:0] a_bank_b_emif_mem_mem_ck,
    output wire [0:0] a_bank_b_emif_mem_mem_ck_n,
    output wire [16:0] a_bank_b_emif_mem_mem_a,
    output wire [0:0] a_bank_b_emif_mem_mem_act_n,
    output wire [1:0] a_bank_b_emif_mem_mem_ba,
    output wire [0:0] a_bank_b_emif_mem_mem_bg,
    output wire [0:0] a_bank_b_emif_mem_mem_cke,
    output wire [0:0] a_bank_b_emif_mem_mem_cs_n,
    output wire [0:0] a_bank_b_emif_mem_mem_odt,
    output wire [0:0] a_bank_b_emif_mem_mem_reset_n,
    inout wire [3:0] a_bank_b_emif_mem_mem_dqs,
    inout wire [3:0] a_bank_b_emif_mem_mem_dqs_n,
    inout wire [31:0] a_bank_b_emif_mem_mem_dq,
    inout wire [3:0] a_bank_b_emif_mem_mem_dbi_n,
    input wire b_memory_ref_clock,
    input wire b_bank_b_emif_oct_oct_rzqin,
    output wire [0:0] b_bank_b_emif_mem_mem_ck,
    output wire [0:0] b_bank_b_emif_mem_mem_ck_n,
    output wire [16:0] b_bank_b_emif_mem_mem_a,
    output wire [0:0] b_bank_b_emif_mem_mem_act_n,
    output wire [1:0] b_bank_b_emif_mem_mem_ba,
    output wire [0:0] b_bank_b_emif_mem_mem_bg,
    output wire [0:0] b_bank_b_emif_mem_mem_cke,
    output wire [0:0] b_bank_b_emif_mem_mem_cs_n,
    output wire [0:0] b_bank_b_emif_mem_mem_odt,
    output wire [0:0] b_bank_b_emif_mem_mem_reset_n,
    inout wire [7:0] b_bank_b_emif_mem_mem_dqs,
    inout wire [7:0] b_bank_b_emif_mem_mem_dqs_n,
    inout wire [63:0] b_bank_b_emif_mem_mem_dq,
    inout wire [7:0] b_bank_b_emif_mem_mem_dbi_n,
    output wire pr_nreset,
    output wire [3:0] pr_address,
    output wire pr_read,
    output wire pr_write,
    output wire [31:0] pr_writedata,
    input  wire [31:0] pr_readdata,
    input  wire pr_waitrequest
);
     wire fit_reset_n;
     wire swap_valid;
    wire swap_ready;
     wire [255:0] swap_base_id;
     wire [31:0] swap_interface_version;
     wire [31:0] swap_persona_id;
     wire swap_image_verified;
    wire [31:0] generation;
    wire [31:0] running_persona_id;
    wire [3:0] control_state;
    wire [2:0] control_status;
     wire [1:0] stream_reset_valid;
    wire [1:0] stream_reset_ready;
    wire [1:0] stream_reset_done;
    wire [1:0][31:0] stream_epoch;
     wire [1:0][$bits(hawkeye_frame_pkg::frame_command_t)-1:0] command;
     wire [1:0] fit_command_valid;
    wire [1:0] fit_command_ready;
    wire [1:0][$bits(hawkeye_frame_pkg::frame_completion_t)-1:0] completion;
    wire [1:0] completion_valid;
     wire [1:0] completion_ready;
    wire isolated;
    wire persona_reset;
    wire [1:0] recovery_required;
     wire [1:0] output_release_valid;
     wire [1:0][$bits(hawkeye_frame_pkg::frame_tag_t)-1:0] output_release_tag;
     wire dma_idle;
     wire fences_idle;
    wire image_start_valid;
     wire image_start_ready;
    wire [31:0] image_persona_id;
     wire image_idle;
    wire image_abort;
     wire image_error;
     wire image_word_valid;
    wire image_word_ready;
     wire [31:0] image_word_data;
     wire image_word_last;
    wire [2:0] last_pr_status;
    wire [2:0] failure_reason;
    import hawkeye_frame_pkg::*;
    localparam logic [1:0] ACTIVE_STREAMS = 2'd1;
    localparam logic [255:0] BASE_ID = 256'h54ef40013f131a7b021f49f48f1193bfb23b93c11c9ec11c516514a87d5baf83;
    wire [1:0] command_valid = fit_command_valid & ACTIVE_STREAMS;
    wire [1:0] command_ready;
    assign fit_command_ready = command_ready & ACTIVE_STREAMS;
    wire a_isolated, b_isolated;
    hawkeye_mem_pkg::mem_request_t persona_request_b, bridge_request_b;
    hawkeye_mem_pkg::mem_response_t persona_response_b, bridge_response_b;
    hawkeye_mem_pkg::mem_request_t persona_request_a, bridge_request_a;
    hawkeye_mem_pkg::mem_response_t persona_response_a, bridge_response_a;
    wire mem_a_awvalid, slot_a_awvalid;
    assign persona_request_a.awvalid = slot_a_awvalid & !a_isolated;
    assign mem_a_awvalid = bridge_request_a.awvalid;
    wire mem_a_awready, slot_a_awready;
    assign bridge_response_a.awready = mem_a_awready;
    assign slot_a_awready = persona_response_a.awready & !a_isolated;
    wire [63:0] mem_a_awaddr, slot_a_awaddr;
    assign persona_request_a.awaddr = slot_a_awaddr;
    assign mem_a_awaddr = bridge_request_a.awaddr;
    wire [6:0] mem_a_awid, slot_a_awid;
    assign persona_request_a.awid = slot_a_awid;
    assign mem_a_awid = bridge_request_a.awid;
    wire mem_a_wvalid, slot_a_wvalid;
    assign persona_request_a.wvalid = slot_a_wvalid & !a_isolated;
    assign mem_a_wvalid = bridge_request_a.wvalid;
    wire mem_a_wready, slot_a_wready;
    assign bridge_response_a.wready = mem_a_wready;
    assign slot_a_wready = persona_response_a.wready & !a_isolated;
    wire [255:0] mem_a_wdata, slot_a_wdata;
    assign persona_request_a.wdata = slot_a_wdata;
    assign mem_a_wdata = bridge_request_a.wdata;
    wire [31:0] mem_a_wstrb, slot_a_wstrb;
    assign persona_request_a.wstrb = slot_a_wstrb;
    assign mem_a_wstrb = bridge_request_a.wstrb;
    wire mem_a_bvalid, slot_a_bvalid;
    assign bridge_response_a.bvalid = mem_a_bvalid;
    assign slot_a_bvalid = persona_response_a.bvalid & !a_isolated;
    wire mem_a_bready, slot_a_bready;
    assign persona_request_a.bready = slot_a_bready & !a_isolated;
    assign mem_a_bready = bridge_request_a.bready;
    wire [1:0] mem_a_bresp, slot_a_bresp;
    assign bridge_response_a.bresp = mem_a_bresp;
    assign slot_a_bresp = persona_response_a.bresp;
    wire [6:0] mem_a_bid, slot_a_bid;
    assign bridge_response_a.bid = mem_a_bid;
    assign slot_a_bid = persona_response_a.bid;
    wire mem_a_arvalid, slot_a_arvalid;
    assign persona_request_a.arvalid = slot_a_arvalid & !a_isolated;
    assign mem_a_arvalid = bridge_request_a.arvalid;
    wire mem_a_arready, slot_a_arready;
    assign bridge_response_a.arready = mem_a_arready;
    assign slot_a_arready = persona_response_a.arready & !a_isolated;
    wire [63:0] mem_a_araddr, slot_a_araddr;
    assign persona_request_a.araddr = slot_a_araddr;
    assign mem_a_araddr = bridge_request_a.araddr;
    wire [7:0] mem_a_arlen, slot_a_arlen;
    assign persona_request_a.arlen = slot_a_arlen;
    assign mem_a_arlen = bridge_request_a.arlen;
    wire [6:0] mem_a_arid, slot_a_arid;
    assign persona_request_a.arid = slot_a_arid;
    assign mem_a_arid = bridge_request_a.arid;
    wire mem_a_rvalid, slot_a_rvalid;
    assign bridge_response_a.rvalid = mem_a_rvalid;
    assign slot_a_rvalid = persona_response_a.rvalid & !a_isolated;
    wire mem_a_rready, slot_a_rready;
    assign persona_request_a.rready = slot_a_rready & !a_isolated;
    assign mem_a_rready = bridge_request_a.rready;
    wire mem_a_rlast, slot_a_rlast;
    assign bridge_response_a.rlast = mem_a_rlast;
    assign slot_a_rlast = persona_response_a.rlast;
    wire [1:0] mem_a_rresp, slot_a_rresp;
    assign bridge_response_a.rresp = mem_a_rresp;
    assign slot_a_rresp = persona_response_a.rresp;
    wire [6:0] mem_a_rid, slot_a_rid;
    assign bridge_response_a.rid = mem_a_rid;
    assign slot_a_rid = persona_response_a.rid;
    wire [255:0] mem_a_rdata, slot_a_rdata;
    assign bridge_response_a.rdata = mem_a_rdata;
    assign slot_a_rdata = persona_response_a.rdata;
    wire a_memory_clk;
    wire a_memory_reset_n;
    wire a_memory_ready;
    wire a_cal_failed;
    wire a_idle;
    wire mem_b_awvalid, slot_b_awvalid;
    assign persona_request_b.awvalid = slot_b_awvalid & !b_isolated;
    assign mem_b_awvalid = bridge_request_b.awvalid;
    wire mem_b_awready, slot_b_awready;
    assign bridge_response_b.awready = mem_b_awready;
    assign slot_b_awready = persona_response_b.awready & !b_isolated;
    wire [63:0] mem_b_awaddr, slot_b_awaddr;
    assign persona_request_b.awaddr = slot_b_awaddr;
    assign mem_b_awaddr = bridge_request_b.awaddr;
    wire [6:0] mem_b_awid, slot_b_awid;
    assign persona_request_b.awid = slot_b_awid;
    assign mem_b_awid = bridge_request_b.awid;
    wire mem_b_wvalid, slot_b_wvalid;
    assign persona_request_b.wvalid = slot_b_wvalid & !b_isolated;
    assign mem_b_wvalid = bridge_request_b.wvalid;
    wire mem_b_wready, slot_b_wready;
    assign bridge_response_b.wready = mem_b_wready;
    assign slot_b_wready = persona_response_b.wready & !b_isolated;
    wire [255:0] mem_b_wdata, slot_b_wdata;
    assign persona_request_b.wdata = slot_b_wdata;
    assign mem_b_wdata = bridge_request_b.wdata;
    wire [31:0] mem_b_wstrb, slot_b_wstrb;
    assign persona_request_b.wstrb = slot_b_wstrb;
    assign mem_b_wstrb = bridge_request_b.wstrb;
    wire mem_b_bvalid, slot_b_bvalid;
    assign bridge_response_b.bvalid = mem_b_bvalid;
    assign slot_b_bvalid = persona_response_b.bvalid & !b_isolated;
    wire mem_b_bready, slot_b_bready;
    assign persona_request_b.bready = slot_b_bready & !b_isolated;
    assign mem_b_bready = bridge_request_b.bready;
    wire [1:0] mem_b_bresp, slot_b_bresp;
    assign bridge_response_b.bresp = mem_b_bresp;
    assign slot_b_bresp = persona_response_b.bresp;
    wire [6:0] mem_b_bid, slot_b_bid;
    assign bridge_response_b.bid = mem_b_bid;
    assign slot_b_bid = persona_response_b.bid;
    wire mem_b_arvalid, slot_b_arvalid;
    assign persona_request_b.arvalid = slot_b_arvalid & !b_isolated;
    assign mem_b_arvalid = bridge_request_b.arvalid;
    wire mem_b_arready, slot_b_arready;
    assign bridge_response_b.arready = mem_b_arready;
    assign slot_b_arready = persona_response_b.arready & !b_isolated;
    wire [63:0] mem_b_araddr, slot_b_araddr;
    assign persona_request_b.araddr = slot_b_araddr;
    assign mem_b_araddr = bridge_request_b.araddr;
    wire [7:0] mem_b_arlen, slot_b_arlen;
    assign persona_request_b.arlen = slot_b_arlen;
    assign mem_b_arlen = bridge_request_b.arlen;
    wire [6:0] mem_b_arid, slot_b_arid;
    assign persona_request_b.arid = slot_b_arid;
    assign mem_b_arid = bridge_request_b.arid;
    wire mem_b_rvalid, slot_b_rvalid;
    assign bridge_response_b.rvalid = mem_b_rvalid;
    assign slot_b_rvalid = persona_response_b.rvalid & !b_isolated;
    wire mem_b_rready, slot_b_rready;
    assign persona_request_b.rready = slot_b_rready & !b_isolated;
    assign mem_b_rready = bridge_request_b.rready;
    wire mem_b_rlast, slot_b_rlast;
    assign bridge_response_b.rlast = mem_b_rlast;
    assign slot_b_rlast = persona_response_b.rlast;
    wire [1:0] mem_b_rresp, slot_b_rresp;
    assign bridge_response_b.rresp = mem_b_rresp;
    assign slot_b_rresp = persona_response_b.rresp;
    wire [6:0] mem_b_rid, slot_b_rid;
    assign bridge_response_b.rid = mem_b_rid;
    assign slot_b_rid = persona_response_b.rid;
    wire [255:0] mem_b_rdata, slot_b_rdata;
    assign bridge_response_b.rdata = mem_b_rdata;
    assign slot_b_rdata = persona_response_b.rdata;
    wire b_memory_clk;
    wire b_memory_reset_n;
    wire b_memory_ready;
    wire b_cal_failed;
    (* noprune *) logic [1:0] bank_b_calibration_status;
    always_ff @(posedge b_memory_clk)
        bank_b_calibration_status <= {b_cal_failed, b_memory_ready};
    wire b_idle;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] ready_meta = 0, ready_sync = 0;
    always_ff @(posedge clk_125m) begin
        ready_meta <= {b_idle, a_idle};
        ready_sync <= ready_meta;
    end
    wire memory_idle = &(ready_sync | ~ACTIVE_STREAMS);
    hawkeye_memory_isolation a_isolate (.memory_clk(a_memory_clk), .isolate(isolated), .isolated(a_isolated));
    hawkeye_memory_isolation b_isolate (.memory_clk(b_memory_clk), .isolate(isolated), .isolated(b_isolated));
    // This fixed flat image boots one slot-aware ProRes stream.
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] a_cal_sync = 0;
    always_ff @(posedge clk_125m or negedge fit_reset_n) begin
        if (!fit_reset_n)
            a_cal_sync <= 0;
        else
            a_cal_sync <= {a_cal_sync[0], a_memory_ready};
    end
    logic [1:0] slot_a_free;
    wire [1:0][1:0] input_slot_free = {2'b00,
        slot_a_free & {2{fit_reset_n && a_cal_sync[1] && stream_reset_ready[0] &&
                          !stream_reset_valid[0] && !recovery_required[0]}}};
    assign isolated = !fit_reset_n;
    assign persona_reset = !fit_reset_n;
    assign generation = fit_reset_n ? 32'd1 : 32'd0;
    assign running_persona_id = fit_reset_n ? 32'd2 : 32'd0;
    assign control_state = fit_reset_n ? 4'd2 : 4'd0;
    assign control_status = fit_reset_n ? 3'd1 : 3'd0;
    assign swap_ready = 0;
    assign image_start_valid = 0;
    assign image_persona_id = 0;
    assign image_abort = 0;
    assign image_word_ready = 0;
    assign {pr_nreset, pr_address, pr_read, pr_write, pr_writedata} = 0;
    assign {last_pr_status, failure_reason} = 0;
    wire pcie_mailbox_clk, pcie_mailbox_reset_n, pcie_legacy_dma_idle;
    wire [11:0] bar_address;
    wire bar_write;
    wire [31:0] bar_writedata, bar_readdata, pio_bar_readdata;
    `include "hawkeye_payload_fit.svh"
    wire request_valid, request_ready, request_write;
    wire [7:0] request_address;
    wire [31:0] request_data, response_data;
    wire response_valid, response_ready, response_error;
    wire memory_request_valid, memory_request_ready, memory_request_write, memory_request_bank;
    wire [63:0] memory_request_address;
    wire [31:0] memory_request_data, memory_response_data;
    wire memory_response_valid, memory_response_ready, memory_response_error;
    wire host_idle;
    wire [1:0] bank_request_valid, bank_request_ready, bank_request_write;
    wire [1:0][63:0] bank_request_address;
    wire [1:0][31:0] bank_request_data, bank_response_data;
    wire [1:0] bank_response_valid, bank_response_ready, bank_response_error;
    wire [1:0] input_available = {1'b0, |input_slot_free[0]};

    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] control_reset_sync = 0;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] pcie_idle_sync = 0;
    always_ff @(posedge clk_125m or negedge pcie_mailbox_reset_n) begin
        if (!pcie_mailbox_reset_n)
            control_reset_sync <= '0;
        else
            control_reset_sync <= {control_reset_sync[0], 1'b1};
    end
    always_ff @(posedge clk_125m or negedge fit_reset_n) begin
        if (!fit_reset_n)
            pcie_idle_sync <= 0;
        else
            pcie_idle_sync <= {pcie_idle_sync[0], pcie_legacy_dma_idle && core_slot_idle};
    end
    assign fit_reset_n = control_reset_sync[1];
    assign dma_idle = host_idle && pcie_idle_sync[1] && control_slot_idle && !(|bulk_block);
    assign fences_idle = host_idle;

`ifdef HAWKEYE_JTAG_MAILBOX
`include "codec_fit_jtag_mailbox.svh"
`else
    hawkeye_pcie_mailbox bar0_mailbox (
        .pcie_clk(pcie_mailbox_clk), .control_clk(clk_125m), .reset_n(pcie_mailbox_reset_n),
        .bar_address, .bar_write, .bar_writedata, .bar_readdata(pio_bar_readdata), .request_valid,
        .request_ready, .request_write, .request_address, .request_data,
        .response_valid, .response_ready, .response_error, .response_data
    );
`endif
    hawkeye_control_mailbox #(.ACTIVE_STREAMS(ACTIVE_STREAMS), .HOST_SLOT_MODE(1'b1)) mailbox_control (
        .clk(clk_125m), .reset_n(fit_reset_n), .command_valid(fit_command_valid), .*);
    hawkeye_host_memory_cdc host_memory (
        .clk(clk_125m), .reset_n(fit_reset_n), .memory_clk({b_memory_clk, a_memory_clk}),
        .memory_reset_n({b_memory_reset_n, a_memory_reset_n}), .request_valid(memory_request_valid),
        .request_ready(memory_request_ready), .request_bank(memory_request_bank),
        .request_write(memory_request_write), .request_address(memory_request_address),
        .request_data(memory_request_data), .response_valid(memory_response_valid),
        .response_ready(memory_response_ready), .response_error(memory_response_error),
        .response_data(memory_response_data), .bank_request_valid, .bank_request_ready, .bank_request_write,
        .bank_request_address, .bank_request_data, .bank_response_valid, .bank_response_ready,
        .bank_response_error, .bank_response_data
    );
    hawkeye_pcie_native_mailbox pcie (
        .clk_125m(clk_125m),
        .pcie_refclk(pcie_refclk),
        .pcie_perst(pcie_perst),
        .pcie_rx(pcie_rx),
        .pcie_tx(pcie_tx),
        .pcie_mailbox_clk(pcie_mailbox_clk),
        .pcie_mailbox_reset_n(pcie_mailbox_reset_n),
        .pcie_legacy_dma_idle(pcie_legacy_dma_idle),
        .bar_address(bar_address),
        .bar_write(bar_write),
        .bar_writedata(bar_writedata),
        .bar_readdata(bar_readdata),
        .core_link(core_link),
        .core_bus_master(core_bus_master),
        .core_config_valid(core_config_valid),
        .core_requester(core_requester),
        .core_rx_valid(core_rx_valid),
        .core_rx_sop(core_rx_sop),
        .core_rx_eop(core_rx_eop),
        .core_rx_error(core_rx_error),
        .core_rx_tlp(core_rx_tlp),
        .hip_tx_ready(hip_tx_ready),
        .hip_tx_valid(hip_tx_valid),
        .hip_tx_sop(hip_tx_sop),
        .hip_tx_eop(hip_tx_eop),
        .hip_tx_empty(hip_tx_empty),
        .hip_tx_tlp(hip_tx_tlp),
        .legacy_valid(legacy_valid),
        .legacy_data_start(legacy_data_start),
        .legacy_sop(legacy_sop),
        .legacy_eop(legacy_eop),
        .legacy_empty(legacy_empty),
        .legacy_tlp(legacy_tlp),
        .legacy_issue(legacy_issue),
        .bulk_busy(bulk_busy)
    );
    sfp_fabric_probe sfp (
        .clk_125m(clk_125m),
        .sfp_rd_b(sfp_rd_b),
        .sfp_rd_c(sfp_rd_c),
        .sfp_td_b(sfp_td_b),
        .sfp_td_c(sfp_td_c),
        .sfp_mod_abs_b(sfp_mod_abs_b),
        .sfp_mod_abs_c(sfp_mod_abs_c),
        .sfp_rx_los_b(sfp_rx_los_b),
        .sfp_rx_los_c(sfp_rx_los_c),
        .sfp_tx_fault_b(sfp_tx_fault_b),
        .sfp_tx_fault_c(sfp_tx_fault_c),
        .sfp_tx_disable_b(sfp_tx_disable_b),
        .sfp_tx_disable_c(sfp_tx_disable_c),
        .Gck0(Gck0),
        .clock_scl(clock_scl),
        .clock_sda(clock_sda)
    );
    hawkeye_codec_emif #(.BANK_B_TRAFFIC(ACTIVE_STREAMS[1])) ddr (
        .clk_125m(clk_125m),
        .a_memory_ref_clock(a_memory_ref_clock),
        .a_clock_feedback(a_clock_feedback),
        .a_bank_b_emif_oct_oct_rzqin(a_bank_b_emif_oct_oct_rzqin),
        .a_bank_b_emif_mem_mem_ck(a_bank_b_emif_mem_mem_ck),
        .a_bank_b_emif_mem_mem_ck_n(a_bank_b_emif_mem_mem_ck_n),
        .a_bank_b_emif_mem_mem_a(a_bank_b_emif_mem_mem_a),
        .a_bank_b_emif_mem_mem_act_n(a_bank_b_emif_mem_mem_act_n),
        .a_bank_b_emif_mem_mem_ba(a_bank_b_emif_mem_mem_ba),
        .a_bank_b_emif_mem_mem_bg(a_bank_b_emif_mem_mem_bg),
        .a_bank_b_emif_mem_mem_cke(a_bank_b_emif_mem_mem_cke),
        .a_bank_b_emif_mem_mem_cs_n(a_bank_b_emif_mem_mem_cs_n),
        .a_bank_b_emif_mem_mem_odt(a_bank_b_emif_mem_mem_odt),
        .a_bank_b_emif_mem_mem_reset_n(a_bank_b_emif_mem_mem_reset_n),
        .a_bank_b_emif_mem_mem_dqs(a_bank_b_emif_mem_mem_dqs),
        .a_bank_b_emif_mem_mem_dqs_n(a_bank_b_emif_mem_mem_dqs_n),
        .a_bank_b_emif_mem_mem_dq(a_bank_b_emif_mem_mem_dq),
        .a_bank_b_emif_mem_mem_dbi_n(a_bank_b_emif_mem_mem_dbi_n),
        .b_memory_ref_clock(b_memory_ref_clock),
        .b_bank_b_emif_oct_oct_rzqin(b_bank_b_emif_oct_oct_rzqin),
        .b_bank_b_emif_mem_mem_ck(b_bank_b_emif_mem_mem_ck),
        .b_bank_b_emif_mem_mem_ck_n(b_bank_b_emif_mem_mem_ck_n),
        .b_bank_b_emif_mem_mem_a(b_bank_b_emif_mem_mem_a),
        .b_bank_b_emif_mem_mem_act_n(b_bank_b_emif_mem_mem_act_n),
        .b_bank_b_emif_mem_mem_ba(b_bank_b_emif_mem_mem_ba),
        .b_bank_b_emif_mem_mem_bg(b_bank_b_emif_mem_mem_bg),
        .b_bank_b_emif_mem_mem_cke(b_bank_b_emif_mem_mem_cke),
        .b_bank_b_emif_mem_mem_cs_n(b_bank_b_emif_mem_mem_cs_n),
        .b_bank_b_emif_mem_mem_odt(b_bank_b_emif_mem_mem_odt),
        .b_bank_b_emif_mem_mem_reset_n(b_bank_b_emif_mem_mem_reset_n),
        .b_bank_b_emif_mem_mem_dqs(b_bank_b_emif_mem_mem_dqs),
        .b_bank_b_emif_mem_mem_dqs_n(b_bank_b_emif_mem_mem_dqs_n),
        .b_bank_b_emif_mem_mem_dq(b_bank_b_emif_mem_mem_dq),
        .b_bank_b_emif_mem_mem_dbi_n(b_bank_b_emif_mem_mem_dbi_n),
        .memory_run(fit_reset_n),
        .a_awvalid(mem_a_awvalid),
        .a_awready(mem_a_awready),
        .a_awaddr(mem_a_awaddr),
        .a_awid(mem_a_awid),
        .a_wvalid(mem_a_wvalid),
        .a_wready(mem_a_wready),
        .a_wdata(mem_a_wdata),
        .a_wstrb(mem_a_wstrb),
        .a_bvalid(mem_a_bvalid),
        .a_bready(mem_a_bready),
        .a_bresp(mem_a_bresp),
        .a_bid(mem_a_bid),
        .a_arvalid(mem_a_arvalid),
        .a_arready(mem_a_arready),
        .a_araddr(mem_a_araddr),
        .a_arlen(mem_a_arlen),
        .a_arid(mem_a_arid),
        .a_rvalid(mem_a_rvalid),
        .a_rready(mem_a_rready),
        .a_rlast(mem_a_rlast),
        .a_rresp(mem_a_rresp),
        .a_rid(mem_a_rid),
        .a_rdata(mem_a_rdata),
        .a_memory_clk(a_memory_clk),
        .a_memory_reset_n(a_memory_reset_n),
        .a_memory_ready(a_memory_ready),
        .a_cal_failed(a_cal_failed),
        .a_idle(a_idle),
        .b_awvalid(mem_b_awvalid),
        .b_awready(mem_b_awready),
        .b_awaddr(mem_b_awaddr),
        .b_awid(mem_b_awid),
        .b_wvalid(mem_b_wvalid),
        .b_wready(mem_b_wready),
        .b_wdata(mem_b_wdata),
        .b_wstrb(mem_b_wstrb),
        .b_bvalid(mem_b_bvalid),
        .b_bready(mem_b_bready),
        .b_bresp(mem_b_bresp),
        .b_bid(mem_b_bid),
        .b_arvalid(mem_b_arvalid),
        .b_arready(mem_b_arready),
        .b_araddr(mem_b_araddr),
        .b_arlen(mem_b_arlen),
        .b_arid(mem_b_arid),
        .b_rvalid(mem_b_rvalid),
        .b_rready(mem_b_rready),
        .b_rlast(mem_b_rlast),
        .b_rresp(mem_b_rresp),
        .b_rid(mem_b_rid),
        .b_rdata(mem_b_rdata),
        .b_memory_clk(b_memory_clk),
        .b_memory_reset_n(b_memory_reset_n),
        .b_memory_ready(b_memory_ready),
        .b_cal_failed(b_cal_failed),
        .b_idle(b_idle)
    );
    hawkeye_host_emif_port #(.PIPELINE_PIO_READ(1'b1), .CAPTURE_PIO_OFFER(1'b1)) a_host_arbiter (
        .clk(a_memory_clk),
        .reset_n(a_memory_reset_n),
        .bridge_idle(base_bridge_idle[0]),
        .persona_request(persona_request_a),
        .persona_response(persona_response_a),
        .bridge_request(base_request[0]),
        .bridge_response(base_response[0]),
        .request_valid(bank_request_valid[0]),
        .request_ready(bank_request_ready[0]),
        .request_write(bank_request_write[0]),
        .request_address(bank_request_address[0]),
        .request_data(bank_request_data[0]),
        .response_valid(bank_response_valid[0]),
        .response_ready(bank_response_ready[0]),
        .response_error(bank_response_error[0]),
        .response_data(bank_response_data[0])
    );
    hawkeye_host_emif_port b_host_arbiter (
        .clk(b_memory_clk),
        .reset_n(b_memory_reset_n),
        .bridge_idle(base_bridge_idle[1]),
        .persona_request(persona_request_b),
        .persona_response(persona_response_b),
        .bridge_request(base_request[1]),
        .bridge_response(base_response[1]),
        .request_valid(bank_request_valid[1]),
        .request_ready(bank_request_ready[1]),
        .request_write(bank_request_write[1]),
        .request_address(bank_request_address[1]),
        .request_data(bank_request_data[1]),
        .response_valid(bank_response_valid[1]),
        .response_ready(bank_response_ready[1]),
        .response_error(bank_response_error[1]),
        .response_data(bank_response_data[1])
    );
    assign command_ready[1] = 0;
    assign completion[1] = '0;
    assign completion_valid[1] = 0;
    assign stream_reset_ready[1] = 0;
    assign stream_reset_done[1] = 0;
    assign stream_epoch[1] = 0;
    assign recovery_required[1] = 0;
    assign slot_b_awvalid = '0;
    assign slot_b_awaddr = '0;
    assign slot_b_awid = '0;
    assign slot_b_wvalid = '0;
    assign slot_b_wdata = '0;
    assign slot_b_wstrb = '0;
    assign slot_b_bready = '0;
    assign slot_b_arvalid = '0;
    assign slot_b_araddr = '0;
    assign slot_b_arlen = '0;
    assign slot_b_arid = '0;
    assign slot_b_rready = '0;

    hevc_av1_host_slot_lane codec_region (
        .clk(clk_125m), .memory_clk(a_memory_clk), .reset(persona_reset),
        .memory_ready(a_cal_sync[1]), .quiesce(1'b0), .persona_epoch(generation),
        .stream_reset_valid(stream_reset_valid[0]), .stream_reset_ready(stream_reset_ready[0]),
        .stream_reset_done(stream_reset_done[0]), .stream_epoch(stream_epoch[0]),
        .quiesced(), .recovery_required(recovery_required[0]),
        .command(command[0]), .command_valid(command_valid[0]), .command_ready(command_ready[0]),
        .completion(completion[0]), .completion_valid(completion_valid[0]), .completion_pop(completion_ready[0]),
        .host_release_tag(output_release_tag[0]), .host_release_valid(output_release_valid[0]),
        .host_release_accepted(), .slot_free(slot_a_free), .host_access_write(1'b0),
        .host_access_address('0), .host_access_bytes('0), .host_access_allowed(), .host_lease_valid(),
        .descriptor_issued(), .codec_result_valid(),
        .awvalid(slot_a_awvalid),
        .awready(slot_a_awready),
        .awaddr(slot_a_awaddr),
        .awid(slot_a_awid),
        .wvalid(slot_a_wvalid),
        .wready(slot_a_wready),
        .wdata(slot_a_wdata),
        .wstrb(slot_a_wstrb),
        .bvalid(slot_a_bvalid),
        .bready(slot_a_bready),
        .bresp(slot_a_bresp),
        .bid(slot_a_bid),
        .arvalid(slot_a_arvalid),
        .arready(slot_a_arready),
        .araddr(slot_a_araddr),
        .arlen(slot_a_arlen),
        .arid(slot_a_arid),
        .rvalid(slot_a_rvalid),
        .rready(slot_a_rready),
        .rlast(slot_a_rlast),
        .rresp(slot_a_rresp),
        .rid(slot_a_rid),
        .rdata(slot_a_rdata)
    );
endmodule
