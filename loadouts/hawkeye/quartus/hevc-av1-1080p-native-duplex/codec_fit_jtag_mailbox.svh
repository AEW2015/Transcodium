    wire [1:0] transport_request_valid, transport_request_ready;
    wire [1:0] transport_response_valid, transport_response_ready;
    wire [1:0][40:0] transport_request;
    wire [1:0][32:0] transport_response;

    hawkeye_pcie_mailbox bar0_mailbox (
        .pcie_clk(pcie_mailbox_clk), .control_clk(clk_125m), .reset_n(pcie_mailbox_reset_n),
        .bar_address, .bar_write, .bar_writedata, .bar_readdata(pio_bar_readdata),
        .request_valid(transport_request_valid[0]), .request_ready(transport_request_ready[0]),
        .request_write(transport_request[0][40]), .request_address(transport_request[0][39:32]),
        .request_data(transport_request[0][31:0]), .response_valid(transport_response_valid[0]),
        .response_ready(transport_response_ready[0]), .response_error(transport_response[0][32]),
        .response_data(transport_response[0][31:0])
    );
    hawkeye_jtag_mailbox jtag_mailbox (
        .control_clk(clk_125m), .reset_n(fit_reset_n),
        .request_valid(transport_request_valid[1]), .request_ready(transport_request_ready[1]),
        .request_write(transport_request[1][40]), .request_address(transport_request[1][39:32]),
        .request_data(transport_request[1][31:0]), .response_valid(transport_response_valid[1]),
        .response_ready(transport_response_ready[1]), .response_error(transport_response[1][32]),
        .response_data(transport_response[1][31:0])
    );
    hawkeye_mailbox_arbiter host_arbiter (
        .clk(clk_125m), .reset_n(fit_reset_n),
        .source_request_valid(transport_request_valid), .source_request_ready(transport_request_ready),
        .source_request(transport_request), .source_response_valid(transport_response_valid),
        .source_response_ready(transport_response_ready), .source_response(transport_response),
        .request_valid, .request_ready, .request({request_write, request_address, request_data}),
        .response_valid, .response_ready, .response({response_error, response_data})
    );
