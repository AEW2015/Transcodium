// A single outstanding bundled-data request and response across clock domains.
// Reset asserts in both domains together. Deassert locally and constrain the
// stable payload crossings to settle ahead of their two-stage toggle paths.
module hawkeye_transaction_cdc #(
    parameter int REQUEST_WIDTH = 41,
    parameter int RESPONSE_WIDTH = 33,
    parameter bit CAPTURE_REQUEST_WHEN_READY = 0
) (
    input  logic source_clk,
    input  logic target_clk,
    input  logic reset_n,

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
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [1:0] source_reset = 0, target_reset = 0;
    always_ff @(posedge source_clk or negedge reset_n) begin
        if (!reset_n)
            source_reset <= '0;
        else
            source_reset <= {source_reset[0], 1'b1};
    end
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

    if (CAPTURE_REQUEST_WHEN_READY) begin : speculative_capture
        // Private until the toggle crosses; freeze after the accepting edge.
        // Both domains reset their validity and toggle state.
        always_ff @(posedge source_clk)
            if (source_request_ready) request_hold <= source_request;
    end else begin : accepted_capture
        always_ff @(posedge source_clk or negedge source_reset[1]) begin
            if (!source_reset[1]) request_hold <= '0;
            else if (source_request_valid && source_request_ready)
                request_hold <= source_request;
        end
    end

    always_ff @(posedge source_clk or negedge source_reset[1]) begin
        if (!source_reset[1]) begin
            request_toggle <= 0;
            response_sync <= '0;
            source_waiting <= 0;
            source_response_valid <= 0;
            source_response <= '0;
        end else begin
            response_sync <= {response_sync[0], response_toggle};
            if (source_request_valid && source_request_ready) begin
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
