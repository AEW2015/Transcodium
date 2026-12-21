    wire core_link, core_bus_master, core_config_valid;
    wire [15:0] core_requester;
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
    wire hawkeye_mem_pkg::mem_request_t base_request [2], payload_bridge_request [2];
    wire hawkeye_mem_pkg::mem_response_t base_response [2], payload_bridge_response [2];

    assign bar_readdata = payload_select ? payload_readdata : pio_bar_readdata;
    assign bulk_block = {|dma_slot_block[1], |dma_slot_block[0]};
    wire [1:0] base_read_buffer_empty;

    assign bridge_request_a = payload_bridge_request[0];
    assign bridge_request_b = payload_bridge_request[1];
    assign payload_bridge_response[0] = bridge_response_a;
    assign payload_bridge_response[1] = bridge_response_b;

    hawkeye_payload_transport #(.MEMORY_BANKS(ACTIVE_STREAMS[1] ? 2 : 1)) payload_dma (
        .core_clk(pcie_mailbox_clk), .control_clk(clk_125m), .reset_n(pcie_mailbox_reset_n),
        .link_ready(core_link), .bus_master(core_bus_master), .config_valid(core_config_valid),
        .memory_clk({b_memory_clk, a_memory_clk}), .memory_reset_n({b_memory_reset_n, a_memory_reset_n}),
        .bridge_idle({b_idle, a_ddr_idle}), .requester_id(core_requester),
        .bar_address, .bar_write, .bar_writedata, .bar_readdata(payload_readdata), .bar_selected(payload_select),
        .bulk_busy, .legacy_idle(pcie_legacy_dma_idle), .legacy_valid, .legacy_sop, .legacy_eop,
        .legacy_empty, .legacy_tlp, .legacy_issue, .rx_valid(core_rx_valid), .rx_sop(core_rx_sop),
        .rx_eop(core_rx_eop), .rx_error(core_rx_error), .rx_tlp(core_rx_tlp),
        .hip_tx_ready, .hip_tx_valid, .hip_tx_sop, .hip_tx_eop, .hip_tx_empty, .hip_tx_tlp,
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
        .dma_slot_block, .capture_claim(dma_capture_claim), .core_idle(core_slot_idle), .control_idle(control_slot_idle),
        .base_bridge_idle, .base_read_buffer_empty, .base_request, .base_response,
        .bridge_request(payload_bridge_request), .bridge_response(payload_bridge_response)
    );
