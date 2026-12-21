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
