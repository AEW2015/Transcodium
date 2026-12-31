// Native H2C transport assembly. Core-side ownership messages must reach
// the static slot manager before admission; bank ports attach to its DDR mux.
module hawkeye_dma_h2c_top #(
    parameter int MEMORY_BANKS = 2,
    parameter bit DUAL_SLOT = 0,
    parameter int RESERVE_TIMEOUT = 250000,
    parameter int COMPLETION_TIMEOUT = 4096,
    parameter int STORE_TIMEOUT = 4096,
    parameter bit REGISTER_RID_MATCH = 0
) (
    input logic core_clk, reset_n, link_up, bus_master, config_valid,
    input logic [1:0] memory_clk,
    input logic [15:0] requester_id, requester_id_next,
    input logic [11:0] bar_address,
    input logic bar_write,
    input logic [31:0] bar_writedata,
    output logic [31:0] bar_readdata,
    output logic bar_selected, dma_busy,
    output logic reserve_valid, reserve_bank, reserve_slot,
    input logic reserve_ready,
    output logic release_valid, release_ok,
    input logic release_ready,
    output logic [31:0] release_length,
    output logic read_valid, read_offer,
    input logic read_issue,
    output logic [255:0] read_tlp,
    input logic rx_valid, rx_sop, rx_eop, rx_error,
    input logic [255:0] rx_tlp,
    output hawkeye_mem_pkg::mem_request_t bank_request [2],
    input hawkeye_mem_pkg::mem_response_t bank_response [2]
);
    import hawkeye_mem_pkg::*;
    logic cmd_valid, slot_granted, cmd_bank, cmd_slot, cmd_ready;
    logic [63:0] cmd_host_base;
    logic [31:0] cmd_host_span, cmd_length;
    logic done_valid, done_ready, quarantine, mem_bank;
    logic [2:0] status;
    mem_request_t mem_request;
    mem_response_t core_response [2];
    mem_response_t mem_response;
    assign mem_response = core_response[mem_bank];

    hawkeye_dma_h2c_bar #(.RESERVE_TIMEOUT(RESERVE_TIMEOUT)) upload_bar (
        .clk(core_clk), .reset_n, .bar_address, .bar_write, .bar_writedata, .bar_readdata, .bar_selected, .dma_busy,
        .reserve_valid, .reserve_bank, .reserve_slot, .reserve_ready, .release_valid, .release_ok,
        .release_ready, .release_length, .cmd_valid, .slot_granted, .cmd_bank, .cmd_slot, .cmd_ready,
        .cmd_host_base, .cmd_host_span, .cmd_length, .done_valid, .quarantine, .done_ready, .status
    );
    hawkeye_dma_h2c #(.DUAL_SLOT(DUAL_SLOT), .COMPLETION_TIMEOUT(COMPLETION_TIMEOUT),
                      .STORE_TIMEOUT(STORE_TIMEOUT), .REGISTER_RID_MATCH(REGISTER_RID_MATCH)) upload (
        .clk(core_clk), .reset_n, .link_up, .bus_master, .config_valid, .requester_id, .requester_id_next,
        .cmd_valid, .slot_granted, .cmd_ready, .slot_held(), .cmd_bank, .cmd_slot,
        .cmd_host_base, .cmd_host_span, .cmd_length, .read_valid, .read_offer, .read_issue, .read_tlp,
        .rx_valid, .rx_sop, .rx_eop, .rx_error, .rx_tlp, .mem_bank, .mem_request, .mem_response,
        .done_valid, .quarantine, .done_ready, .status
    );
    for (genvar bank = 0; bank < MEMORY_BANKS; bank++) begin : crossing
        mem_request_t core_request;
        assign core_request = mem_bank == 1'(bank) ? mem_request : '0;
        hawkeye_dma_write_cdc port_cdc (
            .core_clk, .memory_clk(memory_clk[bank]), .reset_n, .core_request, .core_response(core_response[bank]),
            .memory_request(bank_request[bank]), .memory_response(bank_response[bank])
        );
    end
    for (genvar bank = MEMORY_BANKS; bank < 2; bank++) begin : inactive_banks
        assign core_response[bank] = '0;
        assign bank_request[bank] = '0;
    end
endmodule
