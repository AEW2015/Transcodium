// BAR0 extension for HawkEye's native, qword-aligned register path.
module hawkeye_pcie_mailbox (
    input  logic pcie_clk,
    input  logic control_clk,
    input  logic reset_n,
    input  logic [11:0] bar_address,
    input  logic        bar_write,
    input  logic [31:0] bar_writedata,
    output logic [31:0] bar_readdata,
    output logic        request_valid,
    input  logic        request_ready,
    output logic        request_write,
    output logic [7:0]  request_address,
    output logic [31:0] request_data,
    input  logic        response_valid,
    output logic        response_ready,
    input  logic        response_error,
    input  logic [31:0] response_data
);
    localparam logic [11:0] SIGNATURE = 12'h800;
    localparam logic [11:0] ARGUMENT  = 12'h808;
    localparam logic [11:0] COMMAND   = 12'h810;
    localparam logic [11:0] STATUS    = 12'h818;
    localparam logic [11:0] RESULT    = 12'h820;
    localparam logic [11:0] ACK       = 12'h828;

    logic [31:0] argument;
    logic req_ready, rsp_valid, acknowledge, overrun;
    logic [32:0] reply;
    wire command_write = bar_write && bar_address == COMMAND;
    assign acknowledge = bar_write && bar_address == ACK && bar_writedata[0];

    always_comb begin
        case (bar_address)
            SIGNATURE: bar_readdata = 32'h48434d31; // HCM1
            ARGUMENT: bar_readdata = argument;
            STATUS: bar_readdata = {28'd0, overrun, rsp_valid && reply[32], rsp_valid, req_ready};
            RESULT: bar_readdata = rsp_valid ? reply[31:0] : 32'd0;
            default: bar_readdata = 32'd0;
        endcase
    end

    always_ff @(posedge pcie_clk or negedge reset_n) begin
        if (!reset_n) begin
            argument <= '0;
            overrun <= 0;
        end else begin
            if (bar_write && bar_address == ARGUMENT)
                argument <= bar_writedata;
            if (command_write && !req_ready)
                overrun <= 1;
            else if (acknowledge)
                overrun <= 0;
        end
    end

    hawkeye_transaction_cdc request_bridge (
        .source_clk(pcie_clk), .target_clk(control_clk), .reset_n,
        .source_request_valid(command_write), .source_request_ready(req_ready),
        .source_request({bar_writedata[31], bar_writedata[7:0], argument}),
        .source_response_valid(rsp_valid), .source_response_ready(acknowledge), .source_response(reply),
        .target_request_valid(request_valid), .target_request_ready(request_ready),
        .target_request({request_write, request_address, request_data}), .target_response_valid(response_valid),
        .target_response_ready(response_ready), .target_response({response_error, response_data})
    );
endmodule
