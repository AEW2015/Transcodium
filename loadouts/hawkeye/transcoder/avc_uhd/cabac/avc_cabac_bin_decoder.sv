module avc_cabac_bin_decoder (
    input  logic       clk,
    input  logic       rst,

    input  logic       start_valid,
    output logic       start_ready,
    output logic       start_done,
    output logic       start_error,

    input  logic       bit_valid,
    output logic       bit_ready,
    input  logic       bit_data,

    input  logic       cmd_valid,
    output logic       cmd_ready,
    input  logic [1:0] cmd_mode,
    input  logic [5:0] cmd_state,
    input  logic       cmd_mps,

    output logic       rsp_valid,
    input  logic       rsp_ready,
    output logic       rsp_bin,
    output logic       rsp_context_valid,
    output logic [5:0] rsp_state,
    output logic       rsp_mps,
    output logic       rsp_error,

    output logic [8:0] cod_range,
    output logic [8:0] cod_offset
);
    `include "avc_cabac_tables.svh"

    localparam logic [1:0] DECISION = 2'd0, BYPASS = 2'd1, TERMINATE = 2'd2;
    typedef enum logic [2:0] {AWAIT_START, INITIALIZE, AWAIT_COMMAND, DECODE_BYPASS, RENORMALIZE} phase_t;

    phase_t phase;
    logic [3:0] init_index;
    logic       response_slot, decision_lps, bypass_bin, terminate_bin;
    logic [8:0] lps_range, mps_range, decision_range, terminate_range;
    logic [8:0] shifted_offset, shifted_range;
    logic [9:0] bypass_offset;

    assign response_slot = !rsp_valid || rsp_ready;
    assign start_ready = !rst && phase == AWAIT_START && response_slot;
    assign cmd_ready = !rst && phase == AWAIT_COMMAND && response_slot;
    assign bit_ready = !rst && (phase == INITIALIZE || phase == DECODE_BYPASS || phase == RENORMALIZE);

    assign lps_range = {1'b0, RANGE_LPS[cmd_state][cod_range[7:6]]};
    assign mps_range = cod_range - lps_range;
    assign decision_lps = cod_offset >= mps_range;
    assign decision_range = decision_lps ? lps_range : mps_range;

    assign terminate_range = cod_range - 9'd2;
    assign terminate_bin = cod_offset >= terminate_range;

    assign shifted_offset = {cod_offset[7:0], bit_data};
    assign shifted_range = {cod_range[7:0], 1'b0};
    assign bypass_offset = {cod_offset, bit_data};
    assign bypass_bin = bypass_offset >= {1'b0, cod_range};

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= AWAIT_START;
            init_index <= '0;
            start_done <= 1'b0;
            start_error <= 1'b0;
            rsp_valid <= 1'b0;
            rsp_bin <= 1'b0;
            rsp_context_valid <= 1'b0;
            rsp_state <= '0;
            rsp_mps <= 1'b0;
            rsp_error <= 1'b0;
            cod_range <= '0;
            cod_offset <= '0;
        end else begin
            start_done <= 1'b0;
            if (rsp_ready) rsp_valid <= 1'b0;

            case (phase)
                AWAIT_START: if (start_valid && start_ready) begin
                    cod_range <= 9'd510;
                    cod_offset <= '0;
                    init_index <= '0;
                    start_error <= 1'b0;
                    phase <= INITIALIZE;
                end

                INITIALIZE: if (bit_valid) begin
                    cod_offset <= shifted_offset;
                    if (init_index == 4'd8) begin
                        start_done <= 1'b1;
                        start_error <= shifted_offset >= 9'd510;
                        phase <= shifted_offset >= 9'd510 ? AWAIT_START : AWAIT_COMMAND;
                    end else begin
                        init_index <= init_index + 4'd1;
                    end
                end

                AWAIT_COMMAND: if (cmd_valid && cmd_ready) begin
                    rsp_bin <= 1'b0;
                    rsp_context_valid <= 1'b0;
                    rsp_state <= '0;
                    rsp_mps <= 1'b0;
                    rsp_error <= 1'b0;
                    case (cmd_mode)
                        DECISION: begin
                            rsp_bin <= cmd_mps ^ decision_lps;
                            rsp_context_valid <= 1'b1;
                            rsp_state <= decision_lps ? TRANS_LPS[cmd_state] :
                                         (cmd_state < 6'd62 ? cmd_state + 6'd1 : cmd_state);
                            rsp_mps <= cmd_mps ^ (decision_lps && cmd_state == 6'd0);
                            if (decision_lps) cod_offset <= cod_offset - mps_range;
                            cod_range <= decision_range;
                            if (decision_range[8]) rsp_valid <= 1'b1;
                            else phase <= RENORMALIZE;
                        end

                        BYPASS: phase <= DECODE_BYPASS;

                        TERMINATE: begin
                            rsp_bin <= terminate_bin;
                            cod_range <= terminate_range;
                            if (terminate_bin) begin
                                // Leave the following slice/PCM bits in the upstream reader.
                                rsp_valid <= 1'b1;
                                phase <= AWAIT_START;
                            end else if (terminate_range[8]) begin
                                rsp_valid <= 1'b1;
                            end else begin
                                phase <= RENORMALIZE;
                            end
                        end

                        default: begin
                            rsp_error <= 1'b1;
                            rsp_valid <= 1'b1;
                        end
                    endcase
                end

                DECODE_BYPASS: if (bit_valid) begin
                    cod_offset <= bypass_bin ? 9'(bypass_offset - {1'b0, cod_range}) : shifted_offset;
                    rsp_bin <= bypass_bin;
                    rsp_valid <= 1'b1;
                    phase <= AWAIT_COMMAND;
                end

                RENORMALIZE: if (bit_valid) begin
                    cod_range <= shifted_range;
                    cod_offset <= shifted_offset;
                    if (shifted_range[8]) begin
                        rsp_valid <= 1'b1;
                        phase <= AWAIT_COMMAND;
                    end
                end

                default: phase <= AWAIT_START;
            endcase
        end
    end
endmodule
