// Carry one direction's slot acquisition and fenced finish across clocks.
// A withdrawn acquisition can return a grant, but never starts the engine.
module hawkeye_dma_slot_cdc_channel #(
    parameter int IDENTITY_WIDTH = 34,
    parameter int GRANT_WIDTH = 1
) (
    input logic core_clk, control_clk, reset_n, core_run_n, control_run_n,
    input logic core_acquire_enable, reserve_valid,
    input logic [IDENTITY_WIDTH-1:0] identity,
    output logic reserve_granted,
    output logic [GRANT_WIDTH-1:0] grant_data, raw_grant_data,
    input logic finish_valid, finish_ok,
    output logic finish_ready, core_idle, core_fault,

    output logic control_reserve, control_finish, control_finish_ok,
    output logic [IDENTITY_WIDTH-1:0] control_identity,
    input logic control_granted, control_finished,
    input logic [GRANT_WIDTH-1:0] control_grant_data,
    output logic control_idle
);
    localparam int REQUEST_WIDTH = IDENTITY_WIDTH + 2;
    localparam int RESPONSE_WIDTH = GRANT_WIDTH + 1;
    typedef enum logic [2:0] {IDLE, WAIT_ACQUIRE, HELD, CANCEL, WAIT_FINISH, FAULT} state_t;
    state_t state;
    logic [IDENTITY_WIDTH-1:0] selected;
    logic abandoned, cancelling;
    logic request_ready, response_valid;
    logic [RESPONSE_WIDTH-1:0] response;
    logic target_valid, target_response_valid, target_response_ready;
    logic [REQUEST_WIDTH-1:0] target_request;
    logic [RESPONSE_WIDTH-1:0] target_response;
    logic finish_command;

    wire acquiring = state == IDLE && core_acquire_enable && reserve_valid;
    wire same_reserve = reserve_valid && identity == selected;
    wire same_finish = finish_valid && identity == selected;
    wire finishing = state == CANCEL || (state == HELD && same_finish);
    wire accepted = response[GRANT_WIDTH];
    wire target_ready = control_run_n && !target_response_valid;
    wire target_take = target_valid && target_ready;

    assign reserve_granted = core_run_n && state == WAIT_ACQUIRE && response_valid && accepted &&
                             same_reserve && !abandoned;
    // This is the registered CDC payload. A consumer using it speculatively
    // must still qualify admission with reserve_granted.
    assign raw_grant_data = response[GRANT_WIDTH-1:0];
    assign grant_data = reserve_granted ? raw_grant_data : '0;
    assign finish_ready = core_run_n && state == WAIT_FINISH && response_valid && accepted &&
                          !cancelling && same_finish && !abandoned;
    assign core_idle = core_run_n && state == IDLE && !reserve_valid;
    assign core_fault = state == FAULT;
    assign control_reserve = target_take && !finish_command;
    assign control_finish = target_take && finish_command;
    assign {finish_command, control_finish_ok, control_identity} = target_request;
    assign control_idle = control_run_n && !target_valid && !target_response_valid;

    hawkeye_transaction_cdc #(.REQUEST_WIDTH(REQUEST_WIDTH), .RESPONSE_WIDTH(RESPONSE_WIDTH)) crossing (
        .source_clk(core_clk), .target_clk(control_clk), .reset_n,
        .source_request_valid(core_run_n && (acquiring || finishing)), .source_request_ready(request_ready),
        .source_request({finishing, state == HELD && finish_ok, acquiring ? identity : selected}),
        .source_response_valid(response_valid), .source_response_ready(core_run_n), .source_response(response),
        .target_request_valid(target_valid), .target_request_ready(target_ready), .target_request,
        .target_response_valid, .target_response_ready, .target_response
    );

    always_ff @(posedge core_clk or negedge core_run_n) begin
        if (!core_run_n) begin
            state <= IDLE;
            selected <= '0;
            abandoned <= 0;
            cancelling <= 0;
        end else begin
            case (state)
                IDLE: if (acquiring && request_ready) begin
                    selected <= identity;
                    abandoned <= 0;
                    state <= WAIT_ACQUIRE;
                end
                WAIT_ACQUIRE: begin
                    if (!same_reserve) abandoned <= 1;
                    if (response_valid) begin
                        if (!accepted) state <= IDLE;
                        else if (reserve_granted) state <= HELD;
                        else state <= CANCEL;
                    end
                end
                HELD, CANCEL: if (finishing && request_ready) begin
                    cancelling <= state == CANCEL;
                    abandoned <= 0;
                    state <= WAIT_FINISH;
                end
                WAIT_FINISH: begin
                    if (!cancelling && !same_finish) abandoned <= 1;
                    if (response_valid) begin
                        if (accepted && (cancelling || finish_ready)) state <= IDLE;
                        else state <= FAULT;
                    end
                end
                FAULT: begin end
                default: state <= FAULT;
            endcase
        end
    end

    always_ff @(posedge control_clk or negedge control_run_n) begin
        if (!control_run_n) begin
            target_response_valid <= 0;
            target_response <= '0;
        end else begin
            if (target_response_ready) target_response_valid <= 0;
            if (target_take) begin
                target_response_valid <= 1;
                target_response <= {finish_command ? control_finished : control_granted,
                                    finish_command ? {GRANT_WIDTH{1'b0}} : control_grant_data};
            end
        end
    end
endmodule
