// Opt-in two-slot codec transport with the native packet engines.
module hawkeye_payload_transport #(
    parameter int MEMORY_BANKS = 2,
    parameter bit RX_PAYLOAD_CAPTURED = 1'b0,
    parameter bit REGISTER_RID_MATCH = 1'b0
) (
    input logic core_clk, control_clk, reset_n, link_ready, bus_master, config_valid,
    input logic [1:0] memory_clk, memory_reset_n, bridge_idle,
    input logic [15:0] requester_id, requester_id_next,
    input logic [11:0] bar_address,
    input logic bar_write,
    input logic [31:0] bar_writedata,
    output logic [31:0] bar_readdata,
    output logic [1:0][31:0] bar_read_sources,
    output logic [1:0] bar_read_select,
    output logic bar_selected, bulk_busy,
    input logic legacy_idle, legacy_valid, legacy_sop, legacy_eop,
    input logic [1:0] legacy_empty,
    input logic [255:0] legacy_tlp,
    output logic legacy_issue,
    input logic rx_valid, rx_sop, rx_eop, rx_error,
    input logic [255:0] rx_tlp,
    input logic hip_tx_ready,
    output logic hip_tx_valid, hip_tx_sop, hip_tx_eop,
    output logic [1:0] hip_tx_empty,
    output logic [255:0] hip_tx_tlp,
    input logic acquire_enable, isolated,
    input logic [1:0] active_banks, lease_valid,
    input logic [3:0] input_slot_free,
    input logic [31:0] control_persona_epoch,
    input logic [1:0][31:0] control_stream_epoch,
    input logic [1:0][31:0] lease_length,
    input logic [1:0][$bits(hawkeye_frame_pkg::frame_tag_t)-1:0] lease_tag,
    input logic host_release, host_release_bank,
    input hawkeye_frame_pkg::frame_tag_t host_release_tag,
    output logic host_release_accepted, upload_publish,
    output logic [1:0] upload_publish_target, capture_claim,
    output logic [31:0] upload_publish_bytes,
    output logic [3:0] input_tainted, dma_slot_block,
    output logic control_idle, core_idle,
    output logic [1:0] base_bridge_idle, base_read_buffer_empty,
    input hawkeye_mem_pkg::mem_request_t base_request [2],
    output hawkeye_mem_pkg::mem_response_t base_response [2],
    output hawkeye_mem_pkg::mem_request_t bridge_request [2],
    input hawkeye_mem_pkg::mem_response_t bridge_response [2]
);
    import hawkeye_mem_pkg::*;
    import hawkeye_frame_pkg::*;
    logic read_valid, read_offer, read_issue, write_valid, write_offer, write_issue, write_sop, write_eop;
    (* preserve *) logic rx_sample_valid, rx_sample_enabled;
    logic rx_sample_sop, rx_sample_eop, rx_sample_error;
    logic [255:0] rx_sample_tlp;
    logic [1:0] write_empty;
    logic [255:0] read_tlp, write_tlp;
    logic h2c_busy, c2h_busy, h2c_select, c2h_select;
    logic [31:0] h2c_bar, c2h_bar, result_length, result_marker_length;
    logic h2c_reserve, h2c_bank, h2c_slot, h2c_granted, h2c_release, h2c_released;
    logic c2h_reserve, c2h_bank, c2h_granted, c2h_release, c2h_released;
    logic h2c_release_ok, c2h_release_ok, c2h_slot;
    logic [31:0] upload_length;
    frame_tag_t c2h_tag;
    wire mem_request_t upload_request [2], download_request [2];
    wire mem_response_t upload_response [2], download_response [2];
    assign bulk_busy = h2c_busy || c2h_busy || !core_idle;
    assign bar_selected = h2c_select || c2h_select;
    assign bar_readdata = h2c_select ? h2c_bar : c2h_bar;
    assign bar_read_sources = {c2h_bar, h2c_bar};
    assign bar_read_select = {c2h_select && !h2c_select, h2c_select};

    // Keep the HIP-to-register path free of reset logic.
    always_ff @(posedge core_clk) begin
        rx_sample_valid <= rx_valid;
        rx_sample_enabled <= reset_n;
    end
    if (RX_PAYLOAD_CAPTURED) begin : shared_rx_payload
        assign {rx_sample_sop, rx_sample_eop, rx_sample_error, rx_sample_tlp} = {rx_sop, rx_eop, rx_error, rx_tlp};
    end else begin : private_rx_payload
        always_ff @(posedge core_clk)
            {rx_sample_sop, rx_sample_eop, rx_sample_error, rx_sample_tlp} <= {rx_sop, rx_eop, rx_error, rx_tlp};
    end

    hawkeye_dma_h2c_top #(.DUAL_SLOT(1'b1), .MEMORY_BANKS(MEMORY_BANKS),
                            .REGISTER_RID_MATCH(REGISTER_RID_MATCH)) bulk_upload (
        .core_clk, .reset_n, .link_up(link_ready), .bus_master, .config_valid, .memory_clk, .requester_id, .requester_id_next,
        .bar_address, .bar_write, .bar_writedata, .bar_readdata(h2c_bar),
        .bar_selected(h2c_select), .dma_busy(h2c_busy),
        .reserve_valid(h2c_reserve), .reserve_bank(h2c_bank), .reserve_slot(h2c_slot), .reserve_ready(h2c_granted),
        .release_valid(h2c_release), .release_ok(h2c_release_ok), .release_ready(h2c_released),
        .release_length(upload_length),
        .read_valid, .read_offer, .read_issue, .read_tlp, .rx_valid(rx_sample_valid && rx_sample_enabled), .rx_sop(rx_sample_sop),
        .rx_eop(rx_sample_eop), .rx_error(rx_sample_error), .rx_tlp(rx_sample_tlp),
        .bank_request(upload_request), .bank_response(upload_response)
    );
    hawkeye_dma_c2h_top #(.DUAL_SLOT(1'b1), .MEMORY_BANKS(MEMORY_BANKS),
                            .REGISTER_RID_MATCH(REGISTER_RID_MATCH), .RAW_MARKER_LENGTH(1'b1)) bulk_download (
        .core_clk, .reset_n, .link_up(link_ready), .bus_master, .config_valid, .memory_clk, .memory_reset_n, .requester_id, .requester_id_next,
        .bar_address, .bar_write, .bar_writedata, .bar_readdata(c2h_bar),
        .bar_selected(c2h_select), .dma_busy(c2h_busy),
        .reserve_valid(c2h_reserve), .reserve_bank(c2h_bank), .reserve_tag(c2h_tag),
        .reserve_ready(c2h_granted), .reserve_slot(c2h_slot), .reserve_length(result_length),
        .reserve_marker_length(result_marker_length),
        .release_valid(c2h_release), .release_ready(c2h_released), .release_ok(c2h_release_ok),
        .tx_valid(write_valid), .tx_sop(write_sop), .tx_eop(write_eop), .tx_offer(write_offer), .tx_issue(write_issue),
        .tx_empty(write_empty), .tx_tlp(write_tlp), .bank_request(download_request), .bank_response(download_response)
    );
    wire [1:0] healthy_banks;
    hawkeye_dma_slot_control slot_control (
        .core_clk, .control_clk, .reset_n, .legacy_idle,
        .h2c_reserve, .h2c_bank, .h2c_slot, .h2c_length(upload_length),
        .h2c_release, .h2c_release_ok, .h2c_granted, .h2c_released,
        .c2h_reserve, .c2h_bank, .c2h_tag, .c2h_release, .c2h_release_ok,
        .c2h_granted, .c2h_released, .c2h_slot, .c2h_length(result_length), .c2h_marker_length(result_marker_length),
        .core_idle, .core_fault(), .acquire_enable, .isolated, .active_banks(active_banks & healthy_banks),
        .control_persona_epoch, .control_stream_epoch, .input_slot_free, .lease_valid, .lease_length, .lease_tag,
        .host_release, .host_release_bank, .host_release_tag, .host_release_accepted,
        .upload_publish, .upload_publish_target, .upload_publish_bytes, .input_tainted,
        .dma_slot_block, .capture_claim, .control_dma_idle(control_idle)
    );
    hawkeye_dma_native_tx native_tx (
        .clk(core_clk), .reset_n, .link_ready, .hip_tx_ready,
        .legacy_valid, .legacy_sop, .legacy_eop, .legacy_empty, .legacy_tlp, .legacy_issue,
        .h2c_valid(read_valid), .h2c_offer(read_offer), .h2c_tlp(read_tlp), .h2c_issue(read_issue),
        .c2h_valid(write_valid), .c2h_sop(write_sop), .c2h_eop(write_eop),
        .c2h_empty(write_empty), .c2h_tlp(write_tlp), .c2h_offer(write_offer), .c2h_issue(write_issue),
        .hip_tx_valid, .hip_tx_sop, .hip_tx_eop, .hip_tx_empty, .hip_tx_tlp
    );

    for (genvar bank = 0; bank < MEMORY_BANKS; bank++) begin : banks
        wire arbiter_idle, arbiter_fault;
        (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
        logic [1:0] fault_sync = 0;
        always_ff @(posedge control_clk or negedge reset_n) begin
            if (!reset_n) fault_sync <= 0;
            else fault_sync <= {fault_sync[0], arbiter_fault};
        end
        assign healthy_banks[bank] = !fault_sync[1];
        assign base_bridge_idle[bank] = bridge_idle[bank] && arbiter_idle;
        hawkeye_dma_bank_arbiter #(.WRITE_DEPTH(bank == 0 ? 16 : 8)) arbitration (
            .clk(memory_clk[bank]), .reset_n(memory_reset_n[bank]), .admit(1'b1), .idle(arbiter_idle), .protocol_fault(arbiter_fault),
            .base_read_empty(base_read_buffer_empty[bank]),
            .base_request(base_request[bank]), .upload_request(upload_request[bank]),
            .download_request(download_request[bank]), .base_response(base_response[bank]),
            .upload_response(upload_response[bank]), .download_response(download_response[bank]),
            .memory_request(bridge_request[bank]), .memory_response(bridge_response[bank])
        );
    end
    for (genvar bank = MEMORY_BANKS; bank < 2; bank++) begin : inactive_banks
        assign healthy_banks[bank] = 1'b0;
        assign base_bridge_idle[bank] = bridge_idle[bank];
        assign base_read_buffer_empty[bank] = 1'b1;
        assign bridge_request[bank] = '0;
        assign base_response[bank] = '0;
        assign upload_response[bank] = '0;
        assign download_response[bank] = '0;
    end
endmodule
