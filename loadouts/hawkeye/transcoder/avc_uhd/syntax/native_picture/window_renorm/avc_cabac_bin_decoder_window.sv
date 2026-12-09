// Optional bounded-window CABAC arithmetic. The default separates range selection
// from the variable shifts. Fusing those stages is an independent timing experiment.
module avc_cabac_bin_decoder_window #(
    parameter bit FUSE_COMMAND = 1'b0
) (
    input logic clk, rst,
    input logic start_valid,
    output logic start_ready, start_done, start_error,
    input logic [8:0] window_data,
    input logic [3:0] window_count,
    output logic [3:0] take_count,
    output logic source_wait,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic [1:0] cmd_mode,
    input logic [5:0] cmd_state,
    input logic cmd_mps,
    output logic rsp_valid,
    input logic rsp_ready,
    output logic rsp_bin, rsp_context_valid,
    output logic [5:0] rsp_state,
    output logic rsp_mps, rsp_error,
    output logic [8:0] cod_range, cod_offset
);
    `include "avc_cabac_tables.svh"

    localparam logic [1:0] DECISION = 2'd0, BYPASS = 2'd1, TERMINATE = 2'd2;
    typedef enum logic [2:0] {AWAIT_START, INITIALIZE, AWAIT_COMMAND, DECODE_BYPASS, RENORMALIZE} phase_t;
    phase_t phase;
    logic response_slot, request, decision_lps, bypass_bin, terminate_bin;
    logic [8:0] lps_range, mps_range, decision_range, decision_offset, terminate_range;
    logic [8:0] pre_range, pre_offset, normalized_range, normalized_offset, high_bits;
    logic [9:0] bypass_offset;
    logic [3:0] shifts;
    logic enough;

    function automatic logic [3:0] renorm_shifts(input logic [8:0] value);
        casez (value)
            9'b1????????: return 4'd0;
            9'b01???????: return 4'd1;
            9'b001??????: return 4'd2;
            9'b0001?????: return 4'd3;
            9'b00001????: return 4'd4;
            9'b000001???: return 4'd5;
            9'b0000001??: return 4'd6;
            9'b00000001?: return 4'd7;
            default: return 4'd8;
        endcase
    endfunction

    assign response_slot = !rsp_valid || rsp_ready;
    assign start_ready = !rst && phase == AWAIT_START && response_slot;
    assign cmd_ready = !rst && phase == AWAIT_COMMAND && response_slot;
    assign request = cmd_valid && cmd_ready;
    assign lps_range = {1'b0, RANGE_LPS[cmd_state][cod_range[7:6]]};
    assign mps_range = cod_range - lps_range;
    assign decision_lps = cod_offset >= mps_range;
    assign decision_range = decision_lps ? lps_range : mps_range;
    assign decision_offset = decision_lps ? cod_offset - mps_range : cod_offset;
    assign terminate_range = cod_range - 9'd2;
    assign terminate_bin = cod_offset >= terminate_range;
    assign bypass_offset = {cod_offset, window_data[8]};
    assign bypass_bin = bypass_offset >= {1'b0, cod_range};

    assign pre_range = FUSE_COMMAND && phase == AWAIT_COMMAND ?
                       (cmd_mode == DECISION ? decision_range : terminate_range) : cod_range;
    assign pre_offset = FUSE_COMMAND && phase == AWAIT_COMMAND && cmd_mode == DECISION ?
                        decision_offset : cod_offset;
    assign shifts = renorm_shifts(pre_range);
    assign enough = window_count >= shifts;
    assign high_bits = window_data >> (4'd9 - shifts);
    assign normalized_range = pre_range << shifts;
    assign normalized_offset = (pre_offset << shifts) | high_bits;

    always_comb begin
        take_count = 0;
        source_wait = 0;
        if (!rst) case (phase)
            INITIALIZE: begin
                if (window_count == 9) take_count = 9;
                else source_wait = 1;
            end
            AWAIT_COMMAND: if (request) begin
                if (cmd_mode == BYPASS && window_count != 0) take_count = 1;
                if (FUSE_COMMAND && enough && (cmd_mode == DECISION || (cmd_mode == TERMINATE && !terminate_bin)))
                    take_count = shifts;
            end
            DECODE_BYPASS: begin
                if (window_count != 0) take_count = 1;
                else source_wait = 1;
            end
            RENORMALIZE: begin
                if (enough) take_count = shifts;
                else source_wait = 1;
            end
            default: ;
        endcase
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= AWAIT_START;
            start_done <= 0;
            start_error <= 0;
            rsp_valid <= 0;
            rsp_bin <= 0;
            rsp_context_valid <= 0;
            rsp_state <= '0;
            rsp_mps <= 0;
            rsp_error <= 0;
            cod_range <= '0;
            cod_offset <= '0;
        end else begin
            start_done <= 0;
            if (rsp_ready) rsp_valid <= 0;
            case (phase)
                AWAIT_START: if (start_valid && start_ready) begin
                    cod_range <= 9'd510;
                    cod_offset <= '0;
                    start_error <= 0;
                    phase <= INITIALIZE;
                end
                INITIALIZE: if (take_count != 0) begin
                    cod_offset <= window_data;
                    start_done <= 1;
                    start_error <= window_data >= 9'd510;
                    phase <= window_data >= 9'd510 ? AWAIT_START : AWAIT_COMMAND;
                end
                AWAIT_COMMAND: if (request) begin
                    rsp_bin <= 0;
                    rsp_context_valid <= 0;
                    rsp_state <= '0;
                    rsp_mps <= 0;
                    rsp_error <= 0;
                    case (cmd_mode)
                        DECISION: begin
                            rsp_bin <= cmd_mps ^ decision_lps;
                            rsp_context_valid <= 1;
                            rsp_state <= decision_lps ? TRANS_LPS[cmd_state] :
                                         (cmd_state < 6'd62 ? cmd_state + 6'd1 : cmd_state);
                            rsp_mps <= cmd_mps ^ (decision_lps && cmd_state == 6'd0);
                            cod_range <= decision_range;
                            cod_offset <= decision_offset;
                            if (decision_range[8]) rsp_valid <= 1;
                            else if (FUSE_COMMAND && enough) begin
                                cod_range <= normalized_range;
                                cod_offset <= normalized_offset;
                                rsp_valid <= 1;
                            end else phase <= RENORMALIZE;
                        end
                        BYPASS: if (take_count != 0) begin
                            cod_offset <= bypass_bin ? 9'(bypass_offset - {1'b0, cod_range}) : bypass_offset[8:0];
                            rsp_bin <= bypass_bin;
                            rsp_valid <= 1;
                        end else phase <= DECODE_BYPASS;
                        TERMINATE: begin
                            rsp_bin <= terminate_bin;
                            cod_range <= terminate_range;
                            if (terminate_bin) begin
                                rsp_valid <= 1;
                                phase <= AWAIT_START;
                            end else if (terminate_range[8]) rsp_valid <= 1;
                            else if (FUSE_COMMAND && enough) begin
                                cod_range <= normalized_range;
                                cod_offset <= normalized_offset;
                                rsp_valid <= 1;
                            end else phase <= RENORMALIZE;
                        end
                        default: begin
                            rsp_error <= 1;
                            rsp_valid <= 1;
                        end
                    endcase
                end
                DECODE_BYPASS: if (take_count != 0) begin
                    cod_offset <= bypass_bin ? 9'(bypass_offset - {1'b0, cod_range}) : bypass_offset[8:0];
                    rsp_bin <= bypass_bin;
                    rsp_valid <= 1;
                    phase <= AWAIT_COMMAND;
                end
                RENORMALIZE: if (enough) begin
                    cod_range <= normalized_range;
                    cod_offset <= normalized_offset;
                    rsp_valid <= 1;
                    phase <= AWAIT_COMMAND;
                end
                default: phase <= AWAIT_START;
            endcase
        end
    end
endmodule
