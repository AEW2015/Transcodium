    wire core_link, core_bus_master, core_config_valid;
    wire core_m6_native_up, core_m6_bar_up, core_m6_h2c_up;
    wire [15:0] core_requester, core_requester_next;
    wire core_requester_changes, core_requester_pending;
    wire core_rx_valid, core_rx_sop, core_rx_eop, core_rx_error;
    wire [255:0] core_rx_tlp;
    wire hip_tx_ready, hip_tx_valid, hip_tx_sop, hip_tx_eop;
    wire [1:0] hip_tx_empty, legacy_empty;
    wire [255:0] hip_tx_tlp, legacy_tlp;
    wire legacy_valid, legacy_sop, legacy_eop, legacy_issue, bulk_busy;
    wire [1:0] bulk_block, bulk_lease_valid, base_bridge_idle;
    wire [1:0][31:0] bulk_lease_length;
    wire [1:0][1:0] dma_slot_block, dma_input_tainted, dma_input_free;
    wire [1:0] dma_capture_claim;
    wire dma_release_req, dma_release_bank, dma_release_accepted;
    wire hawkeye_frame_pkg::frame_tag_t dma_release_tag;
    wire dma_upload_publish;
    wire [1:0] dma_upload_target;
    wire [31:0] dma_upload_bytes;
    wire core_slot_idle, control_slot_idle;
    wire payload_select;
    wire [31:0] payload_readdata;
    wire [2:0][31:0] bar_read_sources;
    wire [2:0] bar_read_select;
    wire hawkeye_mem_pkg::mem_request_t base_request [2], payload_bridge_request [2];
    wire hawkeye_mem_pkg::mem_response_t base_response [2], payload_bridge_response [2];

    assign bar_readdata = payload_select ? payload_readdata : pio_bar_readdata;
    assign bar_read_sources[0] = pio_bar_readdata;
    assign bar_read_select[0] = !payload_select;
    wire [1:0] legacy_base_read_empty, v2_base_read_empty;
    wire legacy_bulk_busy, v2_bulk_busy, legacy_core_idle, v2_core_idle, legacy_control_idle, v2_control_idle;
    wire legacy_hip_valid, legacy_hip_sop, legacy_hip_eop, v2_hip_valid, v2_hip_sop, v2_hip_eop;
    wire [1:0] legacy_hip_empty, v2_hip_empty;
    wire [255:0] legacy_hip_tlp, v2_hip_tlp;
    wire legacy_payload_select, v2_payload_select, legacy_issue_old, legacy_issue_v2;
    wire [31:0] legacy_payload_read, v2_payload_read;
    wire [1:0][31:0] legacy_payload_sources, v2_payload_sources;
    wire [1:0] legacy_payload_selects, v2_payload_selects, legacy_bridge_idle, v2_bridge_idle;
    hawkeye_mem_pkg::mem_request_t legacy_bridge_request[2], v2_bridge_request[2], v2_codec_request;
    hawkeye_mem_pkg::mem_response_t legacy_base_response[2], v2_base_response[2];
    assign {hip_tx_valid,hip_tx_sop,hip_tx_eop,hip_tx_empty,hip_tx_tlp} = P4_V2 ?
        {v2_hip_valid,v2_hip_sop,v2_hip_eop,v2_hip_empty,v2_hip_tlp} :
        {legacy_hip_valid,legacy_hip_sop,legacy_hip_eop,legacy_hip_empty,legacy_hip_tlp};
    assign legacy_issue=P4_V2 ? legacy_issue_v2 : legacy_issue_old;
    assign bulk_busy=P4_V2 ? v2_bulk_busy : legacy_bulk_busy;
    assign core_slot_idle=P4_V2 ? v2_core_idle : legacy_core_idle;
    assign control_slot_idle=P4_V2 ? v2_control_idle : legacy_control_idle;
    assign payload_select=P4_V2 ? v2_payload_select : legacy_payload_select;
    assign payload_readdata=P4_V2 ? v2_payload_read : legacy_payload_read;
    assign bar_read_sources[2:1]=P4_V2 ? v2_payload_sources : legacy_payload_sources;
    assign bar_read_select[2:1]=P4_V2 ? v2_payload_selects : legacy_payload_selects;
    assign base_bridge_idle=P4_V2 ? v2_bridge_idle : legacy_bridge_idle;
    assign base_read_buffer_empty=P4_V2 ? v2_base_read_empty : legacy_base_read_empty;
    for (genvar bound_bank=0;bound_bank<2;bound_bank++) begin : select_payload_bank
        assign payload_bridge_request[bound_bank]=P4_V2 ? v2_bridge_request[bound_bank] : legacy_bridge_request[bound_bank];
        assign base_response[bound_bank]=P4_V2 ? v2_base_response[bound_bank] : legacy_base_response[bound_bank];
    end
    assign bulk_block = {|dma_slot_block[1], |dma_slot_block[0]};
    wire [1:0] base_read_buffer_empty;

    assign bridge_request_a = payload_bridge_request[0];
    assign bridge_request_b = payload_bridge_request[1];
    assign payload_bridge_response[0] = bridge_response_a;
    assign payload_bridge_response[1] = bridge_response_b;

    hawkeye_payload_transport #(.MEMORY_BANKS(ACTIVE_STREAMS[1] ? 2 : 1),
                                 .RX_PAYLOAD_CAPTURED(1'b1), .REGISTER_RID_MATCH(1'b1)) payload_dma (
        .core_clk(pcie_mailbox_clk), .control_clk(clk_125m), .reset_n(pcie_mailbox_reset_n && !P4_V2),
        .link_ready(core_link), .bus_master(core_bus_master), .config_valid(core_config_valid),
        .memory_clk({b_memory_clk, a_memory_clk}), .memory_reset_n({b_memory_reset_n, a_memory_reset_n}),
        .bridge_idle({b_idle, a_ddr_idle}), .requester_id(core_requester), .requester_id_next(core_requester_next),
        .bar_address, .bar_write, .bar_writedata, .bar_readdata(legacy_payload_read), .bar_selected(legacy_payload_select),
        .bar_read_sources(legacy_payload_sources), .bar_read_select(legacy_payload_selects),
        .bulk_busy(legacy_bulk_busy), .legacy_idle(pcie_legacy_dma_idle), .legacy_valid, .legacy_sop, .legacy_eop,
        .legacy_empty, .legacy_tlp, .legacy_issue(legacy_issue_old), .rx_valid(core_rx_valid), .rx_sop(core_rx_sop),
        .rx_eop(core_rx_eop), .rx_error(core_rx_error), .rx_tlp(core_rx_tlp),
        .hip_tx_ready, .hip_tx_valid(legacy_hip_valid), .hip_tx_sop(legacy_hip_sop), .hip_tx_eop(legacy_hip_eop), .hip_tx_empty(legacy_hip_empty), .hip_tx_tlp(legacy_hip_tlp),
        .acquire_enable(host_idle && !request_valid),
        .isolated,
        .active_banks({1'b0, a_cal_sync[1] && stream_reset_ready[0] && !stream_reset_valid[0] && !recovery_required[0]}),
        .control_persona_epoch(generation), .control_stream_epoch(stream_epoch),
        .input_slot_free(dma_input_free), .lease_valid(bulk_lease_valid),
        .lease_length(bulk_lease_length), .lease_tag(output_release_tag),
        .host_release(dma_release_req), .host_release_bank(dma_release_bank),
        .host_release_tag(dma_release_tag), .host_release_accepted(dma_release_accepted),
        .upload_publish(dma_upload_publish), .upload_publish_target(dma_upload_target),
        .upload_publish_bytes(dma_upload_bytes), .input_tainted(dma_input_tainted),
        .dma_slot_block, .capture_claim(dma_capture_claim), .core_idle(legacy_core_idle), .control_idle(legacy_control_idle),
        .base_bridge_idle(legacy_bridge_idle), .base_read_buffer_empty(legacy_base_read_empty), .base_request, .base_response(legacy_base_response),
        .bridge_request(legacy_bridge_request), .bridge_response(payload_bridge_response)
    );
