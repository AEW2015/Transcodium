// Route the single host memory transaction to one native EMIF user clock.
module hawkeye_host_memory_cdc (
    input logic clk,
    input logic reset_n,
    input logic [1:0] memory_clk,
    input logic [1:0] memory_reset_n,
    input logic request_valid,
    output logic request_ready,
    input logic request_bank,
    input logic request_write,
    input logic [63:0] request_address,
    input logic [31:0] request_data,
    output logic response_valid,
    input logic response_ready,
    output logic response_error,
    output logic [31:0] response_data,
    output logic [1:0] bank_request_valid,
    input logic [1:0] bank_request_ready,
    output logic [1:0] bank_request_write,
    output logic [1:0][63:0] bank_request_address,
    output logic [1:0][31:0] bank_request_data,
    input logic [1:0] bank_response_valid,
    output logic [1:0] bank_response_ready,
    input logic [1:0] bank_response_error,
    input logic [1:0][31:0] bank_response_data
);
    logic [1:0] source_ready, source_response_valid;
    logic [1:0][32:0] reply;
    logic pending, bank_selected;
    logic reset_while_pending;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] reset_meta, reset_sync;

    wire bank_offline = !reset_sync[request_bank];
    wire [32:0] selected_reply = reply[bank_selected];
    assign request_ready = !pending && (bank_offline || source_ready[request_bank]);
    assign response_valid = pending && (reset_while_pending || !reset_sync[bank_selected] ||
                                        source_response_valid[bank_selected]);
    assign response_data = (reset_while_pending || !reset_sync[bank_selected]) ? 32'd0 : selected_reply[31:0];
    assign response_error = reset_while_pending || !reset_sync[bank_selected] || selected_reply[32];

    for (genvar bank = 0; bank < 2; bank++) begin : banks
        hawkeye_transaction_cdc #(.REQUEST_WIDTH(97)) relay (
            .source_clk(clk), .target_clk(memory_clk[bank]), .reset_n(reset_n && memory_reset_n[bank]),
            .source_request_valid(request_valid && request_ready && !bank_offline && request_bank == 1'(bank)),
            .source_request_ready(source_ready[bank]), .source_request({request_write, request_address, request_data}),
            .source_response_valid(source_response_valid[bank]),
            .source_response_ready(response_ready && pending && bank_selected == 1'(bank)),
            .source_response(reply[bank]), .target_request_valid(bank_request_valid[bank]),
            .target_request_ready(bank_request_ready[bank]),
            .target_request({bank_request_write[bank], bank_request_address[bank], bank_request_data[bank]}),
            .target_response_valid(bank_response_valid[bank]), .target_response_ready(bank_response_ready[bank]),
            .target_response({bank_response_error[bank], bank_response_data[bank]})
        );
    end

    always_ff @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            pending <= 0;
            bank_selected <= 0;
            reset_while_pending <= 0;
            reset_meta <= 0;
            reset_sync <= 0;
        end else begin
            reset_meta <= memory_reset_n;
            reset_sync <= reset_meta;
            if (request_valid && request_ready) begin
                pending <= 1;
                bank_selected <= request_bank;
                reset_while_pending <= bank_offline;
            end else if (response_valid && response_ready) begin
                pending <= 0;
                reset_while_pending <= 0;
            end else if (pending && !reset_sync[bank_selected]) begin
                reset_while_pending <= 1;
            end
        end
    end
endmodule
