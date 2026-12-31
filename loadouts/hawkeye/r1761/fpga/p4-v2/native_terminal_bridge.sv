// Use once per native H2C or C2H engine in the private three-slot route.
module native_terminal_bridge import p4_three_slot_lease_pkg::*; (
    input logic core_clk, control_clk, reset_n,
    input logic cmd_taken,
    input owner_t cmd_owner,
    output logic cmd_arm_ready,
    input logic engine_done, engine_held, engine_quarantine, core_memory_drained,
    input logic [2:0] engine_status,
    output logic engine_done_ready, core_quarantined,
    output logic ledger_done_valid,
    input logic ledger_done_ready,
    output logic [2:0] ledger_status,
    output logic ledger_retire_valid,
    input logic ledger_retire_accepted,
    output owner_t ledger_owner
);
    typedef enum logic [2:0] {IDLE, RUNNING, SEND_DONE, WAIT_DRAIN, SEND_DRAIN, WAIT_DRAIN_ACK} phase_t;
    typedef struct packed {
        owner_t owner;
        logic [2:0] status;
        logic drained;
    } notice_t;

    phase_t phase;
    notice_t source_notice, target_notice;
    logic request_ready, response_valid;
    logic target_valid, target_ready, target_response_valid, target_response_ready;
    logic [1:0] core_running;

    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) core_running <= 0;
        else core_running <= {core_running[0], 1'b1};
    end

    assign cmd_arm_ready = core_running[1] && phase == IDLE && !engine_quarantine && !core_quarantined;
    assign engine_done_ready = core_running[1] && phase == RUNNING;
    assign ledger_done_valid = target_valid && !target_notice.drained;
    assign ledger_retire_valid = target_valid && target_notice.drained;
    assign ledger_status = target_notice.status;
    assign ledger_owner = target_notice.owner;
    assign target_ready = target_notice.drained ? ledger_retire_accepted : ledger_done_ready;

    hawkeye_transaction_cdc #(.REQUEST_WIDTH($bits(notice_t)), .RESPONSE_WIDTH(1)) return_path (
        .source_clk(core_clk), .target_clk(control_clk), .reset_n,
        .source_request_valid(phase == SEND_DONE || phase == SEND_DRAIN),
        .source_request_ready(request_ready), .source_request(source_notice),
        .source_response_valid(response_valid), .source_response_ready(1'b1), .source_response(),
        .target_request_valid(target_valid), .target_request_ready(target_ready), .target_request(target_notice),
        .target_response_valid, .target_response_ready, .target_response(1'b1)
    );

    always_ff @(posedge control_clk or negedge reset_n) begin
        if (!reset_n) target_response_valid <= 0;
        else if (target_response_ready) target_response_valid <= 0;
        else if (target_valid && target_ready) target_response_valid <= 1;
    end

    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) begin
            phase <= IDLE;
            source_notice <= '0;
            core_quarantined <= 0;
        end else begin
            if (engine_quarantine) core_quarantined <= 1;
            case (phase)
                IDLE: if (cmd_taken && cmd_arm_ready) begin
                    source_notice <= '{cmd_owner, 3'd0, 1'b0};
                    phase <= RUNNING;
                end
                RUNNING: if (engine_done && engine_done_ready) begin
                    source_notice.status <= engine_status;
                    phase <= SEND_DONE;
                end
                SEND_DONE: if (request_ready) phase <= WAIT_DRAIN;
                WAIT_DRAIN: if (!engine_held && core_memory_drained &&
                                !engine_quarantine && !core_quarantined) begin
                    source_notice.drained <= 1;
                    phase <= SEND_DRAIN;
                end
                SEND_DRAIN: if (request_ready) phase <= WAIT_DRAIN_ACK;
                WAIT_DRAIN_ACK: if (response_valid) phase <= IDLE;
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
