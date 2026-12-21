// P/B mb_skip_flag transaction, H.264 Table 9-34 and clause 9.3.3.1.1.1.
// Upstream derives same-slice left/top availability. On a successful result,
// commit both the skip flag and updated CABAC state before the next request.
module avc_cabac_mb_skip (
    input  logic        clk, rst,
    input  logic        mb_valid,
    output logic        mb_ready,
    input  logic [15:0] mb_address,
    input  logic [3:0]  mb_slice_type,
    input  logic        left_available, left_skipped, top_available, top_skipped,

    output logic        lookup_valid,
    input  logic        lookup_ready,
    output logic [8:0]  lookup_index,
    input  logic        context_valid,
    output logic        context_ready,
    input  logic [5:0]  context_state,
    input  logic        context_mps,

    output logic        cmd_valid,
    input  logic        cmd_ready,
    output logic [1:0]  cmd_mode,
    output logic [5:0]  cmd_state,
    output logic        cmd_mps,
    input  logic        rsp_valid,
    output logic        rsp_ready,
    input  logic        rsp_bin, rsp_context_valid,
    input  logic [5:0]  rsp_state,
    input  logic        rsp_mps, rsp_error,

    output logic        result_valid,
    input  logic        result_ready,
    output logic [15:0] result_address,
    output logic        result_skipped, result_error, result_context_valid,
    output logic [8:0]  result_context_index,
    output logic [5:0]  result_state,
    output logic        result_mps
);
    typedef enum logic [2:0] {IDLE, LOOKUP, WAIT_CONTEXT, COMMAND, RESPONSE, RESULT} phase_t;
    phase_t phase;
    logic is_p, is_b;
    logic [8:0] left_term, top_term;

    assign is_p = mb_slice_type == 0 || mb_slice_type == 5;
    assign is_b = mb_slice_type == 1 || mb_slice_type == 6;
    assign left_term = {8'b0, left_available && !left_skipped};
    assign top_term = {8'b0, top_available && !top_skipped};
    assign mb_ready = !rst && phase == IDLE;
    assign lookup_valid = !rst && phase == LOOKUP;
    assign lookup_index = result_context_index;
    assign context_ready = !rst && phase == WAIT_CONTEXT;
    assign cmd_valid = !rst && phase == COMMAND;
    assign cmd_mode = 2'd0;  // Context-coded decision.
    assign rsp_ready = !rst && phase == RESPONSE;
    assign result_valid = !rst && phase == RESULT;

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
            cmd_state <= 0;
            cmd_mps <= 0;
            result_address <= 0;
            result_skipped <= 0;
            result_error <= 0;
            result_context_valid <= 0;
            result_context_index <= 0;
            result_state <= 0;
            result_mps <= 0;
        end else case (phase)
            IDLE: if (mb_valid) begin
                result_address <= mb_address;
                result_skipped <= 0;
                result_error <= !(is_p || is_b);
                result_context_valid <= 0;
                result_context_index <= (is_b ? 9'd24 : 9'd11) + left_term + top_term;
                result_state <= 0;
                result_mps <= 0;
                phase <= (is_p || is_b) ? LOOKUP : RESULT;
            end
            LOOKUP: if (lookup_ready) phase <= WAIT_CONTEXT;
            WAIT_CONTEXT: if (context_valid) begin
                cmd_state <= context_state;
                cmd_mps <= context_mps;
                phase <= COMMAND;
            end
            COMMAND: if (cmd_ready) phase <= RESPONSE;
            RESPONSE: if (rsp_valid) begin
                result_error <= rsp_error || !rsp_context_valid;
                if (!rsp_error && rsp_context_valid) begin
                    result_skipped <= rsp_bin;
                    result_context_valid <= 1;
                    result_state <= rsp_state;
                    result_mps <= rsp_mps;
                end
                phase <= RESULT;
            end
            RESULT: if (result_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
