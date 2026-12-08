// One Avalon-MM transaction crosses at a time. A source transfer completes
// only after the PR IP accepted it and the captured read data crossed back.
module hawkeye_pr_avmm_cdc (
    input  logic        source_clk,
    input  logic        pr_clk,
    input  logic        reset_n,
    input  logic        clock_locked,
    input  logic        loader_nreset,
    input  logic [3:0]  source_address,
    input  logic        source_read,
    input  logic        source_write,
    input  logic [31:0] source_writedata,
    output logic [31:0] source_readdata,
    output logic        source_waitrequest,
    output logic        ip_nreset,
    output logic [3:0]  ip_address,
    output logic        ip_read,
    output logic        ip_write,
    output logic [31:0] ip_writedata,
    input  logic [31:0] ip_readdata,
    input  logic        ip_waitrequest
);
    wire bridge_reset_n = reset_n && clock_locked && loader_nreset;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] pr_reset = '0;
    logic source_response_valid;
    logic target_request_valid, target_request_ready;
    logic target_response_valid, target_response_ready;
    logic [31:0] target_response;
    logic write_request;
    wire source_operation = source_read || source_write;
    wire target_accepted = target_request_valid && target_request_ready;

    always_ff @(posedge pr_clk or negedge bridge_reset_n) begin
        if (!bridge_reset_n)
            pr_reset <= '0;
        else
            pr_reset <= {pr_reset[0], 1'b1};
    end

    assign ip_nreset = pr_reset[1];
    assign source_waitrequest = !source_response_valid;
    assign ip_read = ip_nreset && target_request_valid && !write_request;
    assign ip_write = ip_nreset && target_request_valid && write_request;
    assign target_request_ready = ip_nreset && !ip_waitrequest;

    hawkeye_transaction_cdc #(.REQUEST_WIDTH(37), .RESPONSE_WIDTH(32)) clock_crossing (
        .source_clk, .target_clk(pr_clk), .reset_n(bridge_reset_n),
        .source_request_valid(source_operation), .source_request_ready(),
        .source_request({source_write, source_address, source_writedata}),
        .source_response_valid, .source_response_ready(source_operation), .source_response(source_readdata),
        .target_request_valid, .target_request_ready,
        .target_request({write_request, ip_address, ip_writedata}),
        .target_response_valid, .target_response_ready, .target_response
    );

    always_ff @(posedge pr_clk or negedge ip_nreset) begin
        if (!ip_nreset) begin
            target_response_valid <= 0;
            target_response <= 0;
        end else if (target_accepted) begin
            target_response_valid <= 1;
            target_response <= write_request ? 32'd0 : ip_readdata;
        end else if (target_response_ready) begin
            target_response_valid <= 0;
        end
    end
endmodule
