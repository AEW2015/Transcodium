    wire core_link, core_bus_master, core_config_valid;
    wire [15:0] core_requester;
    wire core_rx_valid, core_rx_sop, core_rx_eop, core_rx_error;
    wire [255:0] core_rx_tlp;
    wire hip_tx_ready, hip_tx_valid, hip_tx_sop, hip_tx_eop;
    wire [1:0] hip_tx_empty, legacy_empty;
    wire [255:0] hip_tx_tlp, legacy_tlp;
    wire legacy_valid, legacy_sop, legacy_eop, legacy_issue, bulk_busy;
    wire payload_select;
    wire [31:0] payload_bar_read;
    wire [1:0] bulk_block, bulk_lease_valid, base_bridge_idle;
    wire [1:0][31:0] bulk_lease_length;
    wire hawkeye_mem_pkg::mem_request_t base_request [2], payload_bridge_request [2];
    wire hawkeye_mem_pkg::mem_response_t base_response [2], payload_bridge_response [2];
    assign bar_readdata = payload_select ? payload_bar_read : pio_bar_readdata;
    assign bridge_request_a = payload_bridge_request[0];
    assign bridge_request_b = payload_bridge_request[1];
    assign payload_bridge_response[0] = bridge_response_a;
    assign payload_bridge_response[1] = bridge_response_b;

    hawkeye_payload_transport payload_dma (
        .core_clk(pcie_mailbox_clk), .control_clk(clk_125m), .reset_n(pcie_mailbox_reset_n),
        .link_ready(core_link), .bus_master(core_bus_master), .config_valid(core_config_valid),
        .memory_clk({b_memory_clk, a_memory_clk}), .memory_reset_n({b_memory_reset_n, a_memory_reset_n}),
        .bridge_idle({b_idle, a_idle}), .requester_id(core_requester),
        .bar_address, .bar_write, .bar_writedata, .bar_readdata(payload_bar_read), .bar_selected(payload_select),
        .bulk_busy, .legacy_idle(pcie_legacy_dma_idle), .legacy_valid, .legacy_sop, .legacy_eop,
        .legacy_empty, .legacy_tlp, .legacy_issue,
        .rx_valid(core_rx_valid), .rx_sop(core_rx_sop), .rx_eop(core_rx_eop),
        .rx_error(core_rx_error), .rx_tlp(core_rx_tlp),
        .hip_tx_ready, .hip_tx_valid, .hip_tx_sop, .hip_tx_eop, .hip_tx_empty, .hip_tx_tlp,
        .control_idle(host_idle), .control_request_valid(request_valid), .isolated,
        .upload_available(input_available & ACTIVE_STREAMS), .lease_valid(bulk_lease_valid),
        .lease_length(bulk_lease_length), .lease_tag(output_release_tag), .bulk_block, .base_bridge_idle,
        .base_request, .base_response, .bridge_request(payload_bridge_request), .bridge_response(payload_bridge_response)
    );
