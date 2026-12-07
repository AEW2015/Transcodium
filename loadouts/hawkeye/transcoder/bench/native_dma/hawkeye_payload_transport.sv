// Flat one-slot codec transport with explicit static ownership and native TX.
module hawkeye_payload_transport (
    input logic core_clk, control_clk, reset_n, link_ready, bus_master, config_valid,
    input logic [1:0] memory_clk, memory_reset_n, bridge_idle,
    input logic [15:0] requester_id,
    input logic [11:0] bar_address,
    input logic bar_write,
    input logic [31:0] bar_writedata,
    output logic [31:0] bar_readdata,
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
    input logic control_idle, control_request_valid, isolated,
    input logic [1:0] upload_available, lease_valid,
    input logic [1:0][31:0] lease_length,
    input logic [1:0][$bits(hawkeye_frame_pkg::frame_tag_t)-1:0] lease_tag,
    output logic [1:0] bulk_block, base_bridge_idle,
    input hawkeye_mem_pkg::mem_request_t base_request [2],
    output hawkeye_mem_pkg::mem_response_t base_response [2],
    output hawkeye_mem_pkg::mem_request_t bridge_request [2],
    input hawkeye_mem_pkg::mem_response_t bridge_response [2]
);
    import hawkeye_mem_pkg::*;
    import hawkeye_frame_pkg::*;
    logic read_valid, read_issue, write_valid, write_issue, write_sop, write_eop;
    logic rx_sample_valid, rx_sample_sop, rx_sample_eop, rx_sample_error;
    logic [255:0] rx_sample_tlp;
    logic [1:0] write_empty;
    logic [255:0] read_tlp, write_tlp;
    logic h2c_busy, c2h_busy, h2c_select, c2h_select;
    logic [31:0] h2c_bar, c2h_bar, result_length;
    logic h2c_reserve, h2c_bank, h2c_slot, h2c_granted, h2c_release, h2c_released;
    logic c2h_reserve, c2h_bank, c2h_granted, c2h_release, c2h_released;
    frame_tag_t c2h_tag;
    wire mem_request_t upload_request [2], download_request [2];
    wire mem_response_t upload_response [2], download_response [2];
    assign bulk_busy = h2c_busy || c2h_busy;
    assign bar_selected = h2c_select || c2h_select;
    assign bar_readdata = h2c_select ? h2c_bar : c2h_bar;

    // Register the native Hard IP RX pins before decoding the CplD fields.
    always_ff @(posedge core_clk) begin
        rx_sample_valid <= reset_n && rx_valid;
        {rx_sample_sop, rx_sample_eop, rx_sample_error, rx_sample_tlp} <= {rx_sop, rx_eop, rx_error, rx_tlp};
    end

    hawkeye_dma_h2c_top bulk_upload (
        .core_clk, .reset_n, .link_up(link_ready), .bus_master, .config_valid, .memory_clk, .requester_id,
        .bar_address, .bar_write, .bar_writedata, .bar_readdata(h2c_bar),
        .bar_selected(h2c_select), .dma_busy(h2c_busy),
        .reserve_valid(h2c_reserve), .reserve_bank(h2c_bank), .reserve_slot(h2c_slot), .reserve_ready(h2c_granted),
        .release_valid(h2c_release), .release_ok(), .release_ready(h2c_released), .release_length(),
        .read_valid, .read_issue, .read_tlp, .rx_valid(rx_sample_valid), .rx_sop(rx_sample_sop),
        .rx_eop(rx_sample_eop), .rx_error(rx_sample_error), .rx_tlp(rx_sample_tlp),
        .bank_request(upload_request), .bank_response(upload_response)
    );
    hawkeye_dma_c2h_top bulk_download (
        .core_clk, .reset_n, .link_up(link_ready), .bus_master, .config_valid, .memory_clk, .requester_id,
        .bar_address, .bar_write, .bar_writedata, .bar_readdata(c2h_bar),
        .bar_selected(c2h_select), .dma_busy(c2h_busy),
        .reserve_valid(c2h_reserve), .reserve_bank(c2h_bank), .reserve_tag(c2h_tag),
        .reserve_ready(c2h_granted), .reserve_slot(1'b0), .reserve_length(result_length),
        .release_valid(c2h_release), .release_ready(c2h_released),
        .tx_valid(write_valid), .tx_sop(write_sop), .tx_eop(write_eop), .tx_issue(write_issue),
        .tx_empty(write_empty), .tx_tlp(write_tlp), .bank_request(download_request), .bank_response(download_response)
    );
    hawkeye_dma_ownership ownership (
        .core_clk, .control_clk, .reset_n, .legacy_idle, .h2c_reserve, .h2c_bank, .h2c_slot, .h2c_release,
        .h2c_granted, .h2c_released, .c2h_reserve, .c2h_bank, .c2h_release, .c2h_tag, .c2h_granted,
        .c2h_released, .c2h_length(result_length), .control_idle, .control_request_valid, .isolated,
        .upload_available, .lease_valid, .lease_length, .lease_tag, .bulk_block
    );
    hawkeye_dma_native_tx native_tx (
        .clk(core_clk), .reset_n, .link_ready, .hip_tx_ready,
        .legacy_valid, .legacy_sop, .legacy_eop, .legacy_empty, .legacy_tlp, .legacy_issue,
        .h2c_valid(read_valid), .h2c_tlp(read_tlp), .h2c_issue(read_issue),
        .c2h_valid(write_valid), .c2h_sop(write_sop), .c2h_eop(write_eop),
        .c2h_empty(write_empty), .c2h_tlp(write_tlp), .c2h_issue(write_issue),
        .hip_tx_valid, .hip_tx_sop, .hip_tx_eop, .hip_tx_empty, .hip_tx_tlp
    );

    for (genvar bank = 0; bank < 2; bank++) begin : banks
        hawkeye_dma_bank_mux arbitration (
            .clk(memory_clk[bank]), .reset_n(memory_reset_n[bank]), .bridge_idle(bridge_idle[bank]),
            .base_request(base_request[bank]), .upload_request(upload_request[bank]),
            .download_request(download_request[bank]), .base_response(base_response[bank]),
            .upload_response(upload_response[bank]), .download_response(download_response[bank]),
            .base_bridge_idle(base_bridge_idle[bank]), .bridge_request(bridge_request[bank]),
            .bridge_response(bridge_response[bank])
        );
    end
endmodule
