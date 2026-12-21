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
    logic [1:0] source_lock_sync = '0;
    wire source_run = reset_n && loader_nreset && source_lock_sync[1];

    // Hold PLL loss through two source edges, including when the restarted
    // PLL asserts lock before the static control clock observes the loss.
    always_ff @(posedge source_clk or negedge clock_locked) begin
        if (!clock_locked)
            source_lock_sync <= '0;
        else
            source_lock_sync <= {source_lock_sync[0], 1'b1};
    end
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
    assign source_waitrequest = !(source_response_valid && source_run && clock_locked);
    assign ip_read = ip_nreset && target_request_valid && !write_request;
    assign ip_write = ip_nreset && target_request_valid && write_request;
    assign target_request_ready = ip_nreset && !ip_waitrequest;

    hawkeye_pr_transaction_cdc #(.REQUEST_WIDTH(37), .RESPONSE_WIDTH(32)) clock_crossing (
        .source_clk, .target_clk(pr_clk), .source_run, .reset_n(bridge_reset_n),
        .source_request_valid(source_operation && source_run), .source_request_ready(),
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

// Static PR Avalon request/response crossing with a clock-local source reset.
module hawkeye_pr_transaction_cdc #(
    parameter int REQUEST_WIDTH = 41,
    parameter int RESPONSE_WIDTH = 33
) (
    input  logic source_clk,
    input  logic target_clk,
    input  logic reset_n,
    input  logic source_run,

    input  logic source_request_valid,
    output logic source_request_ready,
    input  logic [REQUEST_WIDTH-1:0] source_request,
    output logic source_response_valid,
    input  logic source_response_ready,
    output logic [RESPONSE_WIDTH-1:0] source_response,

    output logic target_request_valid,
    input  logic target_request_ready,
    output logic [REQUEST_WIDTH-1:0] target_request,
    input  logic target_response_valid,
    output logic target_response_ready,
    input  logic [RESPONSE_WIDTH-1:0] target_response
);
    logic [1:0] source_reset = 0;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] target_reset = 0;
    // Loader isolation and fit reset are generated on source_clk. Consume
    // them as data, avoiding a long same-clock asynchronous recovery path.
    always_ff @(posedge source_clk)
        source_reset <= source_run ? {source_reset[0], 1'b1} : '0;
    always_ff @(posedge target_clk or negedge reset_n) begin
        if (!reset_n)
            target_reset <= '0;
        else
            target_reset <= {target_reset[0], 1'b1};
    end

    logic request_toggle, response_toggle;
    (* preserve *) logic [REQUEST_WIDTH-1:0] request_hold;
    (* preserve *) logic [RESPONSE_WIDTH-1:0] response_hold;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] request_sync, response_sync;
    logic source_waiting;
    typedef enum logic [1:0] {TARGET_IDLE, TARGET_OFFER, TARGET_WAIT} target_state_t;
    target_state_t target_state;

    assign source_request_ready = source_reset[1] && !source_waiting && !source_response_valid;
    assign target_request_valid = target_state == TARGET_OFFER;
    assign target_response_ready = target_state == TARGET_WAIT;

    always_ff @(posedge source_clk) begin
        if (!source_reset[1]) begin
            request_toggle <= 0;
            response_sync <= '0;
            request_hold <= '0;
            source_waiting <= 0;
            source_response_valid <= 0;
            source_response <= '0;
        end else begin
            response_sync <= {response_sync[0], response_toggle};
            if (source_request_valid && source_request_ready) begin
                request_hold <= source_request;
                request_toggle <= ~request_toggle;
                source_waiting <= 1;
            end
            if (source_waiting && response_sync[1] == request_toggle) begin
                source_response <= response_hold;
                source_response_valid <= 1;
                source_waiting <= 0;
            end else if (source_response_valid && source_response_ready) begin
                source_response_valid <= 0;
            end
        end
    end

    always_ff @(posedge target_clk or negedge target_reset[1]) begin
        if (!target_reset[1]) begin
            request_sync <= '0;
            response_toggle <= 0;
            response_hold <= '0;
            target_request <= '0;
            target_state <= TARGET_IDLE;
        end else begin
            request_sync <= {request_sync[0], request_toggle};
            case (target_state)
                TARGET_IDLE: if (request_sync[1] != response_toggle) begin
                    target_request <= request_hold;
                    target_state <= TARGET_OFFER;
                end
                TARGET_OFFER: if (target_request_ready) target_state <= TARGET_WAIT;
                TARGET_WAIT: if (target_response_valid) begin
                    response_hold <= target_response;
                    response_toggle <= request_sync[1];
                    target_state <= TARGET_IDLE;
                end
                default: target_state <= TARGET_IDLE;
            endcase
        end
    end
endmodule
