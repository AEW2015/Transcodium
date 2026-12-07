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
    inout wire [7:0] b_bank_b_emif_mem_mem_dbi_n
);
    logic [3:0] pr_pll_startup = '0;
    wire pr_clk, pr_clock_locked;
    wire ip_nreset, ip_read, ip_write, ip_waitrequest;
    wire [3:0] ip_address;
    wire [31:0] ip_writedata, ip_readdata;
    always_ff @(posedge clk_125m)
        if (!(&pr_pll_startup)) pr_pll_startup <= pr_pll_startup + 1'b1;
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
    wire pr_nreset;
    wire [3:0] pr_address;
    wire pr_read;
    wire pr_write;
    wire [31:0] pr_writedata;
     wire [31:0] pr_readdata;
     wire pr_waitrequest;
    wire [2:0] last_pr_status;
    wire [2:0] failure_reason;
    import hawkeye_frame_pkg::*;
    localparam logic [1:0] ACTIVE_STREAMS = 2'd1;
    localparam logic [255:0] BASE_ID = 256'h61e79573752e5a977309e9095f0ab61357a49779a52b9ac509d28d2d81d93b73;
    wire [1:0] command_valid = fit_command_valid & ACTIVE_STREAMS;
    wire [1:0] command_ready;
    assign fit_command_ready = command_ready & ACTIVE_STREAMS;
    wire persona_quiesce;
    wire [1:0] persona_idle;
    wire [1:0][$bits(frame_command_t)-1:0] persona_command;
    wire [1:0] persona_command_valid, persona_command_ready, force_keyframe;
    wire [1:0][$bits(persona_result_t)-1:0] persona_result;
    wire [1:0] persona_result_valid;
    wire [1:0] persona_release_valid;
    wire [1:0][$bits(frame_tag_t)-1:0] persona_release_tag;
    wire a_isolated, b_isolated;
    wire identity_valid;
    wire [31:0] identity_persona_id;

    wire [1:0] fence_valid = persona_result_valid;
    wire [1:0][$bits(frame_tag_t)-1:0] fence_tag;
    for (genvar stream = 0; stream < 2; stream++) begin : output_fences
        persona_result_t result;
        assign result = persona_result[stream];
        assign fence_tag[stream] = result.tag;
    end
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
    wire a_b_buffer_valid, a_b_buffer_ready, a_b_buffer_empty;
    assign slot_a_bvalid = a_b_buffer_valid & !a_isolated;
    wire mem_a_bready, slot_a_bready;
    assign persona_request_a.bready = a_b_buffer_ready & !a_isolated;
    assign mem_a_bready = bridge_request_a.bready;
    wire [1:0] mem_a_bresp, slot_a_bresp;
    assign bridge_response_a.bresp = mem_a_bresp;
    wire [6:0] mem_a_bid, slot_a_bid;
    assign bridge_response_a.bid = mem_a_bid;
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
    wire a_r_buffer_valid, a_r_buffer_ready, a_r_buffer_empty;
    assign slot_a_rvalid = a_r_buffer_valid & !a_isolated;
    wire mem_a_rready, slot_a_rready;
    assign persona_request_a.rready = a_r_buffer_ready & !a_isolated;
    assign mem_a_rready = bridge_request_a.rready;
    wire mem_a_rlast, slot_a_rlast;
    assign bridge_response_a.rlast = mem_a_rlast;
    wire [1:0] mem_a_rresp, slot_a_rresp;
    assign bridge_response_a.rresp = mem_a_rresp;
    wire [6:0] mem_a_rid, slot_a_rid;
    assign bridge_response_a.rid = mem_a_rid;
    wire [255:0] mem_a_rdata, slot_a_rdata;
    assign bridge_response_a.rdata = mem_a_rdata;
    wire a_memory_clk;
    wire a_memory_reset_n;
    wire a_memory_ready;
    wire a_cal_failed;
    wire a_idle;
    logic a_drained;
    always_ff @(posedge a_memory_clk or negedge a_memory_reset_n) begin
        if (!a_memory_reset_n)
            a_drained <= 0;
        else
            a_drained <= a_idle && a_r_buffer_empty && a_b_buffer_empty;
    end
    hawkeye_pr_read_buffer a_partition_reads (
        .clk(a_memory_clk), .reset_n(a_memory_reset_n && !a_isolated),
        .input_valid(persona_response_a.rvalid && !a_isolated),
        .input_ready(a_r_buffer_ready),
        .input_payload({persona_response_a.rlast, persona_response_a.rresp,
                        persona_response_a.rid, persona_response_a.rdata}),
        .output_valid(a_r_buffer_valid), .output_ready(slot_a_rready && !a_isolated),
        .output_payload({slot_a_rlast, slot_a_rresp, slot_a_rid, slot_a_rdata}),
        .empty(a_r_buffer_empty)
    );
    hawkeye_pr_read_buffer #(.WIDTH(9)) a_partition_writes (
        .clk(a_memory_clk), .reset_n(a_memory_reset_n && !a_isolated),
        .input_valid(persona_response_a.bvalid && !a_isolated),
        .input_ready(a_b_buffer_ready),
        .input_payload({persona_response_a.bresp, persona_response_a.bid}),
        .output_valid(a_b_buffer_valid), .output_ready(slot_a_bready && !a_isolated),
        .output_payload({slot_a_bresp, slot_a_bid}),
        .empty(a_b_buffer_empty)
    );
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
    wire b_r_buffer_valid, b_r_buffer_ready, b_r_buffer_empty;
    assign slot_b_rvalid = b_r_buffer_valid & !b_isolated;
    wire mem_b_rready, slot_b_rready;
    assign persona_request_b.rready = b_r_buffer_ready & !b_isolated;
    assign mem_b_rready = bridge_request_b.rready;
    wire mem_b_rlast, slot_b_rlast;
    assign bridge_response_b.rlast = mem_b_rlast;
    wire [1:0] mem_b_rresp, slot_b_rresp;
    assign bridge_response_b.rresp = mem_b_rresp;
    wire [6:0] mem_b_rid, slot_b_rid;
    assign bridge_response_b.rid = mem_b_rid;
    wire [255:0] mem_b_rdata, slot_b_rdata;
    assign bridge_response_b.rdata = mem_b_rdata;
    wire b_memory_clk;
    wire b_memory_reset_n;
    wire b_memory_ready;
    wire b_cal_failed;
    wire b_idle;
    logic b_drained;
    always_ff @(posedge b_memory_clk or negedge b_memory_reset_n) begin
        if (!b_memory_reset_n)
            b_drained <= 0;
        else
            b_drained <= b_idle && b_r_buffer_empty;
    end
    hawkeye_pr_read_buffer b_partition_reads (
        .clk(b_memory_clk), .reset_n(b_memory_reset_n && !b_isolated),
        .input_valid(persona_response_b.rvalid && !b_isolated),
        .input_ready(b_r_buffer_ready),
        .input_payload({persona_response_b.rlast, persona_response_b.rresp,
                        persona_response_b.rid, persona_response_b.rdata}),
        .output_valid(b_r_buffer_valid), .output_ready(slot_b_rready && !b_isolated),
        .output_payload({slot_b_rlast, slot_b_rresp, slot_b_rid, slot_b_rdata}),
        .empty(b_r_buffer_empty)
    );
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] ready_meta = 0, ready_sync = 0;
    always_ff @(posedge clk_125m) begin
        ready_meta <= {b_drained, a_drained};
        ready_sync <= ready_meta;
    end
    wire memory_idle = &(ready_sync | ~ACTIVE_STREAMS);
    hawkeye_memory_isolation a_isolate (.memory_clk(a_memory_clk), .isolate(isolated), .isolated(a_isolated));
    hawkeye_memory_isolation b_isolate (.memory_clk(b_memory_clk), .isolate(isolated), .isolated(b_isolated));
    hawkeye_static_control #(.BASE_ID(BASE_ID)) control (.clk(clk_125m), .reset_n(fit_reset_n), .*);
    wire pcie_mailbox_clk, pcie_mailbox_reset_n, pcie_legacy_dma_idle;
    wire [11:0] bar_address;
    wire bar_write;
    wire [31:0] bar_writedata, bar_readdata;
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
    wire [1:0] input_available = command_ready & persona_idle & ready_sync & ~command_valid;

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
            pcie_idle_sync <= {pcie_idle_sync[0], pcie_legacy_dma_idle};
    end
    assign fit_reset_n = control_reset_sync[1];
    assign dma_idle = host_idle && pcie_idle_sync[1];
    assign fences_idle = host_idle;

`ifdef HAWKEYE_JTAG_MAILBOX
`include "codec_fit_jtag_mailbox.svh"
`else
    hawkeye_pcie_mailbox bar0_mailbox (
        .pcie_clk(pcie_mailbox_clk), .control_clk(clk_125m), .reset_n(pcie_mailbox_reset_n),
        .bar_address, .bar_write, .bar_writedata, .bar_readdata, .request_valid,
        .request_ready, .request_write, .request_address, .request_data,
        .response_valid, .response_ready, .response_error, .response_data
    );
`endif
    hawkeye_control_mailbox #(.ACTIVE_STREAMS(ACTIVE_STREAMS)) mailbox_control (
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
        .bar_readdata(bar_readdata)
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
    hawkeye_pr_iopll pr_clock_pll (
        .refclk(clk_125m),
        .rst(!(&pr_pll_startup)),
        .outclk_0(pr_clk),
        .locked(pr_clock_locked)
    );
    hawkeye_pr_ip physical_pr_controller (
        .clk(pr_clk),
        .nreset(ip_nreset),
        .avmm_slave_address(ip_address),
        .avmm_slave_read(ip_read),
        .avmm_slave_write(ip_write),
        .avmm_slave_writedata(ip_writedata),
        .avmm_slave_readdata(ip_readdata),
        .avmm_slave_waitrequest(ip_waitrequest)
    );
    hawkeye_pr_avmm_cdc pr_avalon (
        .source_clk(clk_125m),
        .pr_clk(pr_clk),
        .reset_n(fit_reset_n),
        .clock_locked(pr_clock_locked),
        .loader_nreset(pr_nreset),
        .source_address(pr_address),
        .ip_address(ip_address),
        .source_read(pr_read),
        .ip_read(ip_read),
        .source_write(pr_write),
        .ip_write(ip_write),
        .source_writedata(pr_writedata),
        .ip_writedata(ip_writedata),
        .source_readdata(pr_readdata),
        .ip_readdata(ip_readdata),
        .source_waitrequest(pr_waitrequest),
        .ip_waitrequest(ip_waitrequest),
        .ip_nreset(ip_nreset)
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
    hawkeye_host_emif_port a_host_arbiter (
        .clk(a_memory_clk),
        .reset_n(a_memory_reset_n),
        .bridge_idle(a_idle),
        .persona_request(persona_request_a),
        .persona_response(persona_response_a),
        .bridge_request(bridge_request_a),
        .bridge_response(bridge_response_a),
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
    if (ACTIVE_STREAMS[1]) begin : bank_b_host_path
        hawkeye_host_emif_port b_host_arbiter (
            .clk(b_memory_clk),
            .reset_n(b_memory_reset_n),
            .bridge_idle(b_idle),
            .persona_request(persona_request_b),
            .persona_response(persona_response_b),
            .bridge_request(bridge_request_b),
            .bridge_response(bridge_response_b),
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
    end else begin : bank_b_host_disabled
        assign {bank_request_ready[1], bank_response_valid[1],
                bank_response_error[1], bank_response_data[1]} = '0;
        assign persona_response_b = '0;
        assign bridge_request_b = '0;
    end

    (* noprune *) logic [1:0] bank_b_calibration_status;
    always_ff @(posedge b_memory_clk)
        bank_b_calibration_status <= {b_cal_failed, b_memory_ready};
    hawkeye_prores_persona codec_region (
        .clk_125m(clk_125m),
        .persona_reset(persona_reset),
        .persona_quiesce(persona_quiesce),
        .persona_idle(persona_idle),
        .recovery_required(recovery_required),
        .persona_command(persona_command),
        .persona_command_valid(persona_command_valid),
        .persona_command_ready(persona_command_ready),
        .force_keyframe(force_keyframe),
        .persona_result(persona_result),
        .persona_result_valid(persona_result_valid),
        .persona_release_valid(persona_release_valid),
        .persona_release_tag(persona_release_tag),
        .identity_valid(identity_valid),
        .identity_persona_id(identity_persona_id),
        .a_memory_clk(a_memory_clk),
        .a_memory_ready(a_memory_ready),
        .slot_a_awvalid(slot_a_awvalid),
        .slot_a_awready(slot_a_awready),
        .slot_a_awaddr(slot_a_awaddr),
        .slot_a_awid(slot_a_awid),
        .slot_a_wvalid(slot_a_wvalid),
        .slot_a_wready(slot_a_wready),
        .slot_a_wdata(slot_a_wdata),
        .slot_a_wstrb(slot_a_wstrb),
        .slot_a_bvalid(slot_a_bvalid),
        .slot_a_bready(slot_a_bready),
        .slot_a_bresp(slot_a_bresp),
        .slot_a_bid(slot_a_bid),
        .slot_a_arvalid(slot_a_arvalid),
        .slot_a_arready(slot_a_arready),
        .slot_a_araddr(slot_a_araddr),
        .slot_a_arlen(slot_a_arlen),
        .slot_a_arid(slot_a_arid),
        .slot_a_rvalid(slot_a_rvalid),
        .slot_a_rready(slot_a_rready),
        .slot_a_rlast(slot_a_rlast),
        .slot_a_rresp(slot_a_rresp),
        .slot_a_rid(slot_a_rid),
        .slot_a_rdata(slot_a_rdata),
        .b_memory_clk(b_memory_clk),
        .b_memory_ready(b_memory_ready),
        .slot_b_awvalid(slot_b_awvalid),
        .slot_b_awready(slot_b_awready),
        .slot_b_awaddr(slot_b_awaddr),
        .slot_b_awid(slot_b_awid),
        .slot_b_wvalid(slot_b_wvalid),
        .slot_b_wready(slot_b_wready),
        .slot_b_wdata(slot_b_wdata),
        .slot_b_wstrb(slot_b_wstrb),
        .slot_b_bvalid(slot_b_bvalid),
        .slot_b_bready(slot_b_bready),
        .slot_b_bresp(slot_b_bresp),
        .slot_b_bid(slot_b_bid),
        .slot_b_arvalid(slot_b_arvalid),
        .slot_b_arready(slot_b_arready),
        .slot_b_araddr(slot_b_araddr),
        .slot_b_arlen(slot_b_arlen),
        .slot_b_arid(slot_b_arid),
        .slot_b_rvalid(slot_b_rvalid),
        .slot_b_rready(slot_b_rready),
        .slot_b_rlast(slot_b_rlast),
        .slot_b_rresp(slot_b_rresp),
        .slot_b_rid(slot_b_rid),
        .slot_b_rdata(slot_b_rdata)
    );
endmodule
