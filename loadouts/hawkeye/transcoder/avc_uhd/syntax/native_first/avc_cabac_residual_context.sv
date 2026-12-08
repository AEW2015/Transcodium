// Adapt a residual context index to the syntax workers' shared CABAC bank interface.
module avc_cabac_residual_context (
    input logic clk, rst,
    input logic request_valid,
    output logic request_ready,
    input logic [1:0] request_mode,
    input logic [8:0] request_context,
    output logic response_valid,
    input logic response_ready,
    output logic response_bin, response_error,
    output logic lookup_valid,
    output logic [8:0] lookup_index,
    input logic context_valid,
    input logic [5:0] context_state,
    input logic context_mps,
    output logic update_valid,
    output logic [8:0] update_index,
    output logic [5:0] update_state,
    output logic update_mps,
    output logic cmd_valid,
    input logic cmd_ready,
    output logic [1:0] cmd_mode,
    output logic [5:0] cmd_state,
    output logic cmd_mps,
    input logic rsp_valid,
    output logic rsp_ready,
    input logic rsp_bin, rsp_context_valid, rsp_error,
    input logic [5:0] rsp_state,
    input logic rsp_mps
);
    typedef enum logic [1:0] {IDLE, CONTEXT, COMMAND, RESPONSE} phase_t;
    phase_t phase;

    assign request_ready = !rst && phase == IDLE;
    assign lookup_valid = request_valid && request_ready && request_mode == 0;
    assign lookup_index = request_context;
    assign cmd_valid = !rst && phase == COMMAND;
    assign response_valid = !rst && phase == RESPONSE && rsp_valid;
    assign response_bin = rsp_bin;
    assign response_error = rsp_error || (cmd_mode == 0 && !rsp_context_valid);
    assign rsp_ready = !rst && phase == RESPONSE && response_ready;
    assign update_valid = response_valid && response_ready && cmd_mode == 0 && !response_error;
    assign update_state = rsp_state;
    assign update_mps = rsp_mps;

    always_ff @(posedge clk) begin
        if (rst) phase <= IDLE;
        else case (phase)
            IDLE: if (request_valid) begin
                update_index <= request_context;
                cmd_mode <= request_mode;
                {cmd_state, cmd_mps} <= '0;
                phase <= request_mode == 0 ? CONTEXT : COMMAND;
            end
            CONTEXT: if (context_valid) begin
                {cmd_state, cmd_mps} <= {context_state, context_mps};
                phase <= COMMAND;
            end
            COMMAND: if (cmd_ready) phase <= RESPONSE;
            RESPONSE: if (response_valid && response_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
