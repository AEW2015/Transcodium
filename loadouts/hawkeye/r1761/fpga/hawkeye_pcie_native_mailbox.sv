module hawkeye_pcie_native_mailbox #(
    parameter bit SPLIT_COMPLETION_SOURCES = 1'b0,
    parameter bit SHARED_RX_CAPTURE = 1'b0,
    parameter bit SPLIT_LOCAL_DECODE = 1'b0,
    parameter bit SPECULATIVE_TX_OFFER = 1'b0,
    parameter bit LEGACY_DIAGNOSTICS = 1'b1,
    parameter bit EXTENDED_PAYLOAD_BAR = 1'b0
) (
    input  wire clk_125m,
    input  wire pcie_refclk, pcie_perst,
    input  wire [0:0] pcie_rx,
    output wire [0:0] pcie_tx,
    output wire pcie_mailbox_clk, pcie_mailbox_reset_n, pcie_legacy_dma_idle,
    output wire [11:0] bar_address,
    output wire bar_write,
    output wire [31:0] bar_writedata,
    input  wire [31:0] bar_readdata,
    input  wire [2:0][31:0] bar_read_sources,
    input  wire [2:0] bar_read_select,
    output wire core_link, core_bus_master, core_config_valid,
    output wire core_m6_native_up, core_m6_bar_up, core_m6_h2c_up,
    output wire [15:0] core_requester, core_requester_next,
    output wire core_requester_changes, core_requester_pending,
    output wire core_rx_valid, core_rx_sop, core_rx_eop, core_rx_error,
    output wire [255:0] core_rx_tlp,
    output wire hip_tx_ready, x1_posted_pending, x1_fault,
    input wire x1_dma_permit,
    input wire hip_tx_valid, hip_tx_sop, hip_tx_eop,
    input wire [1:0] hip_tx_empty,
    input wire [255:0] hip_tx_tlp,
    output wire legacy_valid, legacy_sop, legacy_eop,
    output wire [1:0] legacy_empty,
    output wire [255:0] legacy_tlp,
    input wire legacy_issue, bulk_busy
);
    wire core_clk, phy_locked, hip_reset, clear_stream, link_up;
    wire [4:0] ltssm;
    wire [3:0] lane_count;
    wire [1:0] pipe_rate;
    wire tx_valid, tx_ready, tx_sop, tx_eop, rx_valid, rx_sop, rx_eop, rx_error;
    wire [1:0] tx_empty;
    wire [255:0] tx_data, rx_data;
    wire [7:0] rx_bar;
    wire [3:0] cfg_address;
    wire [31:0] cfg_value;

    wire x1_idle, legacy_idle;
    wire tx64_ready, tx64_valid, tx64_sop, tx64_eop;
    wire rx64_valid, rx64_sop, rx64_eop, rx64_error;
    wire [63:0] tx64_data, rx64_data;
    wire [7:0] rx64_bar;

    native_hip endpoint (
        .pld_clk(core_clk),
        .coreclkout_hip(core_clk),
        .refclk(pcie_refclk),
        .npor(pcie_perst),
        .pin_perst(pcie_perst),
        .pld_core_ready(phy_locked),
        .serdes_pll_locked(phy_locked),
        .reset_status(hip_reset),
        .test_in(32'h00000188),
        .simu_mode_pipe(1'b0),
        .dlup(link_up),
        .lane_act(lane_count),
        .ltssmstate(ltssm),
        .tx_st_sop(tx64_sop),
        .tx_st_eop(tx64_eop),
        .tx_st_err(1'b0),
        .tx_st_valid(tx64_valid),
        .tx_st_ready(tx64_ready),
        .tx_st_data(tx64_data),
        .rx_st_sop(rx64_sop),
        .rx_st_eop(rx64_eop),
        .rx_st_err(rx64_error),
        .rx_st_valid(rx64_valid),
        .rx_st_ready(1'b1),
        .rx_st_data(rx64_data),
        .clr_st(clear_stream),
        .rx_st_bar(rx64_bar),
        .rx_st_mask(1'b0),
        .tx_cred_fc_sel(2'b00),
        .sim_pipe_pclk_in('0),
        .sim_pipe_rate(pipe_rate),
        .phystatus0('0),
        .rxdata0('0),
        .rxdatak0('0),
        .rxelecidle0('0),
        .rxstatus0('0),
        .rxvalid0('0),
        .rxdataskip0('0),
        .rxblkst0('0),
        .rxsynchd0('0),
        .rx_in0(pcie_rx[0]),
        .tx_out0(pcie_tx[0]),
        .app_int_sts('0),
        .app_msi_num('0),
        .app_msi_req('0),
        .app_msi_tc('0),
        .pm_auxpwr('0),
        .pm_data('0),
        .pme_to_cr('0),
        .pm_event('0),
        .hpg_ctrler('0),
        .tl_cfg_add(cfg_address),
        .tl_cfg_ctl(cfg_value),
        .cpl_err('0),
        .cpl_pending('0)
    );

    logic reset, link_up_sync;
    (* preserve, dont_merge, dont_retime *) logic native_link_q;
    logic [3:0] cfg_address_sample, cfg_address_prev;
    logic [31:0] cfg_value_sample, cfg_value_prev;
    logic config_valid, bus_master;
    logic [15:0] requester_id;
    wire cfg_pair_stable = cfg_address_sample == cfg_address_prev && cfg_value_sample == cfg_value_prev;
    wire cfg_updates_rid = cfg_pair_stable && cfg_address_sample == 4'hf;
    (* preserve, dont_retime *) logic previous_rid_differs;

    // Compare the sample that is about to become cfg_value_prev against
    // the ID that will be current after this edge. On a valid update both
    // receive the same RID. Reset and link loss instead clear the current ID.
    always_ff @(posedge core_clk) begin
        if (reset || !link_up_sync)
            previous_rid_differs <= |cfg_value_sample[12:0];
        else if (cfg_updates_rid)
            previous_rid_differs <= 1'b0;
        else
            previous_rid_differs <= cfg_value_sample[12:0] != requester_id[15:3];
    end

    always_ff @(posedge core_clk) begin
        reset <= hip_reset || clear_stream;
        link_up_sync <= link_up;
        native_link_q <= link_up;
        cfg_address_sample <= cfg_address;
        cfg_value_sample <= cfg_value;
        cfg_address_prev <= cfg_address_sample;
        cfg_value_prev <= cfg_value_sample;
        if (reset || !link_up_sync) begin
            config_valid <= 1'b0;
            bus_master <= 1'b0;
            requester_id <= '0;
        end else if (cfg_pair_stable) begin
            case (cfg_address_sample)
                4'h3: bus_master <= cfg_value_sample[10];
                4'hf: begin
                    requester_id <= {cfg_value_sample[12:0], 3'b000};
                    config_valid <= 1'b1;
                end
                default: begin end
            endcase
        end
    end

    assign pcie_mailbox_clk = core_clk;
    // Same three sampled HIP inputs, same edge as reset and link_up_sync.
    // Keep the active-low release off CLKCTRL. Replicas are synchronous
    // registers, with no change to the asynchronous clear of any consumer.
    (* maxfan = 96, altera_attribute = "-name GLOBAL_SIGNAL OFF" *)
    logic sampled_mailbox_up;
    (* preserve, dont_merge, dont_retime, maxfan = 96, altera_attribute = "-name GLOBAL_SIGNAL OFF" *)
    logic sampled_m6_native_up, sampled_m6_bar_up, sampled_m6_h2c_up;
    wire mailbox_up_at_capture = link_up && !hip_reset && !clear_stream;
    always_ff @(posedge core_clk) begin
        sampled_mailbox_up <= mailbox_up_at_capture;
        if (EXTENDED_PAYLOAD_BAR) begin
            // Separate loads at the existing HIP capture stage. None
            // samples the prior mailbox reset or the prior link register.
            sampled_m6_native_up <= mailbox_up_at_capture;
            sampled_m6_bar_up <= mailbox_up_at_capture;
            sampled_m6_h2c_up <= mailbox_up_at_capture;
        end
    end
    assign pcie_mailbox_reset_n = sampled_mailbox_up;
    assign core_m6_native_up = EXTENDED_PAYLOAD_BAR ? sampled_m6_native_up : sampled_mailbox_up;
    assign core_m6_bar_up = EXTENDED_PAYLOAD_BAR ? sampled_m6_bar_up : sampled_mailbox_up;
    assign core_m6_h2c_up = EXTENDED_PAYLOAD_BAR ? sampled_m6_h2c_up : sampled_mailbox_up;

    assign core_link = native_link_q;
    assign core_bus_master = bus_master;
    assign core_config_valid = config_valid;
    assign core_requester = requester_id;
    // Predict requester_id on the active edge. The consuming DMA matcher
    // is held in pcie_mailbox_reset_n while either reset or link loss applies.
    assign core_requester_next =
        cfg_updates_rid ? {cfg_value_sample[12:0], 3'b000} : requester_id;
    // A qualified update has identical current and preceding samples.
    // Use the stored comparison to avoid decoding the 16-bit forecast here.
    assign core_requester_changes = cfg_updates_rid && previous_rid_differs;
    // An accepted update always has two matching F samples. Its first
    // sample alone is sufficient to pause DMA, never to declare a fault.
    assign core_requester_pending = cfg_address_prev == 4'hf && previous_rid_differs;
    wire [255:0] received_data;
    wire received_sop, received_eop, received_error, received_bar0;
    wire received_write_pair;
    if (SHARED_RX_CAPTURE) begin : shared_rx_capture
        // Keep one first-stage bank at the HIP. Each consumer still samples
        // valid with its own reset policy on the same edge as this bank.
        (* preserve, dont_replicate *) logic [255:0] data_q;
        (* preserve, dont_replicate *) logic sop_q, eop_q, error_q, bar0_q;
        always_ff @(posedge core_clk) begin
            data_q <= rx_data;
            {sop_q, eop_q, error_q, bar0_q} <= {rx_sop, rx_eop, rx_error, rx_bar[0]};
        end
        // The data bank and former qualifier sampled on the same edge.
        assign received_write_pair = data_q[35] && !data_q[14];
        assign {received_sop, received_eop, received_error, received_bar0, received_data} =
               {sop_q, eop_q, error_q, bar0_q, data_q};
    end else begin : private_rx_capture
        assign received_write_pair = 1'b0;
        assign {received_sop, received_eop, received_error, received_bar0, received_data} =
               {rx_sop, rx_eop, rx_error, rx_bar[0], rx_data};
    end
    assign {core_rx_valid, core_rx_sop, core_rx_eop, core_rx_error, core_rx_tlp} =
           {rx_valid, received_sop, received_eop, received_error, received_data};
    assign hip_tx_ready = tx_ready;
    assign pcie_legacy_dma_idle = legacy_idle && x1_idle;
    hawkeye_gen3x1 x1 (
        .clk(core_clk), .up(sampled_mailbox_up), .master(bus_master),
        .dma_permit(x1_dma_permit), .rid_pending(core_requester_pending),
        .id_valid(config_valid && !core_requester_changes), .current_id(requester_id),
        .rx64_valid, .rx64_sop, .rx64_eop, .rx64_error, .rx64_data, .rx64_bar,
        .rx_valid, .rx_sop, .rx_eop, .rx_error, .rx_bar, .rx_data,
        .tx_valid, .tx_sop, .tx_eop, .tx_empty, .tx_data,
        .tx_ready, .tx_idle(x1_idle), .posted_pending(x1_posted_pending), .fault(x1_fault),
        .tx64_ready, .tx64_valid, .tx64_sop, .tx64_eop, .tx64_data
    );
    assign {tx_valid, tx_sop, tx_eop, tx_empty, tx_data} =
           {hip_tx_valid, hip_tx_sop, hip_tx_eop, hip_tx_empty, hip_tx_tlp};
    hawkeye_native_dma_mailbox #(.SPLIT_COMPLETION_SOURCES(SPLIT_COMPLETION_SOURCES),
                                 .RX_PAYLOAD_CAPTURED(SHARED_RX_CAPTURE),
                                 .RX_WRITE_PAIR_CAPTURED(SHARED_RX_CAPTURE),
                                 .SPLIT_LOCAL_DECODE(SPLIT_LOCAL_DECODE),
                                 .SPECULATIVE_TX_OFFER(SPECULATIVE_TX_OFFER),
                                 .LEGACY_DIAGNOSTICS(LEGACY_DIAGNOSTICS), .EXTENDED_PAYLOAD_BAR(EXTENDED_PAYLOAD_BAR)) application (
        .clk(core_clk), .reset(reset), .link_up(link_up_sync), .bus_master(bus_master),
        .config_valid(config_valid), .requester_id(requester_id),
        .rx_valid(rx_valid), .rx_sop(received_sop), .rx_eop(received_eop), .rx_error(received_error),
        .rx_bar({rx_bar[7:1], received_bar0}), .rx_data(received_data), .rx_write_pair(received_write_pair), .tx_ready(legacy_issue), .tx_valid(legacy_valid),
        .tx_data(legacy_tlp), .tx_empty(legacy_empty), .tx_sop(legacy_sop), .tx_eop(legacy_eop),
        .block_legacy_dma(bulk_busy),
        .mailbox_address(bar_address), .mailbox_write(bar_write),
        .mailbox_writedata(bar_writedata), .mailbox_readdata(bar_readdata),
        .mailbox_read_sources(bar_read_sources), .mailbox_read_select(bar_read_select),
        .legacy_dma_idle(legacy_idle)
    );

    wire tck, tdi, capture_dr, shift_dr, instruction;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [14:0] status_meta = '0, status_sync = '0;
    logic [31:0] response = '0;
    always_ff @(posedge tck) begin
        status_meta <= {pcie_perst, link_up, pipe_rate == 2'b11, !reset, pipe_rate, lane_count, ltssm};
        status_sync <= status_meta;
        if (capture_dr)
            response <= instruction ? {17'b0, status_sync} : 32'h48455043;
        else if (shift_dr)
            response <= {tdi, response[31:1]};
    end
    sld_virtual_jtag #(.sld_auto_instance_index("NO"), .sld_instance_index(0), .sld_ir_width(1)) jtag (
        .tck(tck), .tdi(tdi), .tdo(response[0]), .ir_in(instruction), .ir_out(1'b0),
        .virtual_state_cdr(capture_dr), .virtual_state_sdr(shift_dr)
    );
endmodule
