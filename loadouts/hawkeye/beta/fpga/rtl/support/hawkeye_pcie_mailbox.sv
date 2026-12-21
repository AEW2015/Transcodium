// BAR0 extension for HawkEye's native, qword-aligned register path.
module hawkeye_pcie_mailbox #(
    parameter bit CAPTURE_REQUEST_WHEN_READY = 0
) (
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
    // Stage the decoded posted writes and the PIO read address together.
    // The completion bank samples PIO read data on the following edge.
    // Split the late posted-write predicate from the address decode.
    // Preserve both their alignment and the original consumption edge.
    logic [11:0] read_address_q;
    (* preserve, dont_retime *) logic posted_q;
    wire argument_write = posted_q && read_address_q == ARGUMENT;
    wire command_write = posted_q && read_address_q == COMMAND;
    logic [31:0] write_data_q;
    always_ff @(posedge pcie_clk) begin
        write_data_q <= bar_writedata;
        read_address_q <= bar_address;
    end
    always_ff @(posedge pcie_clk or negedge reset_n) begin
        if (!reset_n) posted_q <= 1'b0;
        else posted_q <= bar_write;
    end
    assign acknowledge = posted_q && read_address_q == ACK && write_data_q[0];

    always_comb begin
        case (read_address_q)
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
            if (argument_write)
                argument <= write_data_q;
            if (command_write && !req_ready)
                overrun <= 1;
            else if (acknowledge)
                overrun <= 0;
        end
    end

    hawkeye_transaction_cdc #(
        .CAPTURE_REQUEST_WHEN_READY(CAPTURE_REQUEST_WHEN_READY)
    ) request_bridge (
        .source_clk(pcie_clk), .target_clk(control_clk), .reset_n,
        .source_request_valid(command_write), .source_request_ready(req_ready),
        .source_request({write_data_q[31], write_data_q[7:0], argument}),
        .source_response_valid(rsp_valid), .source_response_ready(acknowledge), .source_response(reply),
        .target_request_valid(request_valid), .target_request_ready(request_ready),
        .target_request({request_write, request_address, request_data}), .target_response_valid(response_valid),
        .target_response_ready(response_ready), .target_response({response_error, response_data})
    );
endmodule
