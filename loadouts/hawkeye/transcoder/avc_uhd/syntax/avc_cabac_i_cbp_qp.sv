// I-macroblock coded_block_pattern and mb_qp_delta for progressive 8-bit 4:2:0.
// mb_type and prediction syntax precede this stage. PCM follows its own path.
module avc_cabac_i_cbp_qp (
    input  logic        clk, rst,
    input  logic        mb_valid,
    output logic        mb_ready,
    input  logic [15:0] mb_address,
    input  logic [4:0]  mb_type,
    input  logic [3:0]  mb_i16_cbp_luma,
    input  logic [1:0]  mb_i16_cbp_chroma,
    input  logic [5:0]  previous_qp_y,
    input  logic        previous_delta_nonzero,
    input  logic        left_available, top_available, left_pcm, top_pcm,
    input  logic [1:0]  left_luma_right_edge, top_luma_bottom_edge,
    input  logic [1:0]  left_cbp_chroma, top_cbp_chroma,

    output logic        lookup_valid,
    input  logic        lookup_ready,
    output logic [8:0]  lookup_index,
    input  logic        context_valid,
    output logic        context_ready,
    input  logic [5:0]  context_state,
    input  logic        context_mps,
    output logic        update_valid,
    input  logic        update_ready,
    output logic [8:0]  update_index,
    output logic [5:0]  update_state,
    output logic        update_mps,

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
    output logic        result_error, result_delta_present,
    output logic [3:0]  result_cbp_luma,
    output logic [1:0]  result_cbp_chroma,
    output logic [5:0]  result_qp_y,
    output logic signed [6:0] result_qp_delta
);
    typedef enum logic [2:0] {IDLE, LOOKUP, CONTEXT, COMMAND, RESPONSE, UPDATE, RESULT} phase_t;
    typedef enum logic [2:0] {LUMA, CHROMA_PRESENT, CHROMA_HIGH, QP_START, QP_UNARY} syntax_bin_t;
    phase_t phase;
    syntax_bin_t syntax_bin;
    logic saved_bin, saved_previous_delta, left_bottom_clear, top_right_clear;
    logic [1:0] luma_index;
    logic [5:0] unary_count;
    logic [8:0] chroma_present_context, chroma_high_context, initial_luma_context;
    logic [1:0] effective_left_chroma, effective_top_chroma;
    logic signed [6:0] magnitude, delta;
    logic signed [7:0] qp_sum;
    logic [5:0] wrapped_qp;

    assign mb_ready = !rst && phase == IDLE;
    assign lookup_valid = !rst && phase == LOOKUP;
    assign context_ready = !rst && phase == CONTEXT;
    assign update_valid = !rst && phase == UPDATE;
    assign update_index = lookup_index;
    assign cmd_valid = !rst && phase == COMMAND;
    assign cmd_mode = 2'd0;
    assign rsp_ready = !rst && phase == RESPONSE;
    assign result_valid = !rst && phase == RESULT;

    // Available external neighbors contribute when their adjacent luma bit is
    // clear. Unavailable and PCM neighbors contribute zero for the luma bins.
    assign initial_luma_context = 9'd73 + {8'b0, left_available && !left_pcm && !left_luma_right_edge[0]} +
                                         {7'b0, top_available && !top_pcm && !top_luma_bottom_edge[0], 1'b0};
    assign effective_left_chroma = left_available ? (left_pcm ? 2'd2 : left_cbp_chroma) : 2'd0;
    assign effective_top_chroma = top_available ? (top_pcm ? 2'd2 : top_cbp_chroma) : 2'd0;
    assign magnitude = $signed({2'b0, unary_count[5:1]}) + $signed({6'b0, unary_count[0]});
    assign delta = unary_count[0] ? magnitude : -magnitude;
    assign qp_sum = $signed({2'b0, result_qp_y}) + 8'(delta);
    assign wrapped_qp = 6'(qp_sum < 0 ? qp_sum + 8'sd52 : qp_sum > 51 ? qp_sum - 8'sd52 : qp_sum);

    task automatic decision(input syntax_bin_t use_bin, input logic [8:0] index);
        syntax_bin <= use_bin;
        lookup_index <= index;
        phase <= LOOKUP;
    endtask

    task automatic begin_qp(input logic previous_nonzero);
        result_delta_present <= 1;
        decision(QP_START, 9'd60 + {8'b0, previous_nonzero});
    endtask

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
            syntax_bin <= LUMA;
            saved_bin <= 0;
            saved_previous_delta <= 0;
            left_bottom_clear <= 0;
            top_right_clear <= 0;
            luma_index <= 0;
            unary_count <= 0;
            chroma_present_context <= 0;
            chroma_high_context <= 0;
            lookup_index <= 0;
            update_state <= 0;
            update_mps <= 0;
            cmd_state <= 0;
            cmd_mps <= 0;
            result_address <= 0;
            result_error <= 0;
            result_delta_present <= 0;
            result_cbp_luma <= 0;
            result_cbp_chroma <= 0;
            result_qp_y <= 0;
            result_qp_delta <= 0;
        end else case (phase)
            IDLE: if (mb_valid) begin
                result_address <= mb_address;
                result_error <= 0;
                result_delta_present <= 0;
                result_cbp_luma <= 0;
                result_cbp_chroma <= 0;
                result_qp_y <= previous_qp_y;
                result_qp_delta <= 0;
                saved_previous_delta <= previous_delta_nonzero;
                left_bottom_clear <= left_available && !left_pcm && !left_luma_right_edge[1];
                top_right_clear <= top_available && !top_pcm && !top_luma_bottom_edge[1];
                chroma_present_context <= 9'd77 + {8'b0, effective_left_chroma != 0} +
                                          {7'b0, effective_top_chroma != 0, 1'b0};
                chroma_high_context <= 9'd81 + {8'b0, effective_left_chroma == 2} +
                                       {7'b0, effective_top_chroma == 2, 1'b0};
                luma_index <= 0;
                unary_count <= 0;
                if (mb_type >= 25 || previous_qp_y > 51 ||
                    (mb_type != 0 && (!(mb_i16_cbp_luma inside {0, 15}) || mb_i16_cbp_chroma > 2))) begin
                    result_error <= 1;
                    phase <= RESULT;
                end else if (mb_type == 0) begin
                    decision(LUMA, initial_luma_context);
                end else begin
                    result_cbp_luma <= mb_i16_cbp_luma;
                    result_cbp_chroma <= mb_i16_cbp_chroma;
                    begin_qp(previous_delta_nonzero);
                end
            end
            LOOKUP: if (lookup_ready) phase <= CONTEXT;
            CONTEXT: if (context_valid) begin
                cmd_state <= context_state;
                cmd_mps <= context_mps;
                phase <= COMMAND;
            end
            COMMAND: if (cmd_ready) phase <= RESPONSE;
            RESPONSE: if (rsp_valid) begin
                if (rsp_error || !rsp_context_valid) begin
                    result_error <= 1;
                    phase <= RESULT;
                end else begin
                    saved_bin <= rsp_bin;
                    update_state <= rsp_state;
                    update_mps <= rsp_mps;
                    phase <= UPDATE;
                end
            end
            UPDATE: if (update_ready) begin
                case (syntax_bin)
                    LUMA: begin
                        result_cbp_luma[luma_index] <= saved_bin;
                        luma_index <= luma_index + 1'b1;
                        case (luma_index)
                            0: decision(LUMA, 9'd73 + {8'b0, !saved_bin} + {7'b0, top_right_clear, 1'b0});
                            1: decision(LUMA, 9'd73 + {8'b0, left_bottom_clear} + {7'b0, !result_cbp_luma[0], 1'b0});
                            2: decision(LUMA, 9'd73 + {8'b0, !saved_bin} + {7'b0, !result_cbp_luma[1], 1'b0});
                            default: decision(CHROMA_PRESENT, chroma_present_context);
                        endcase
                    end
                    CHROMA_PRESENT: begin
                        if (saved_bin) decision(CHROMA_HIGH, chroma_high_context);
                        else if (result_cbp_luma != 0) begin_qp(saved_previous_delta);
                        else phase <= RESULT;
                    end
                    CHROMA_HIGH: begin
                        result_cbp_chroma <= saved_bin ? 2'd2 : 2'd1;
                        begin_qp(saved_previous_delta);
                    end
                    QP_START: begin
                        if (saved_bin) begin
                            unary_count <= 1;
                            decision(QP_UNARY, 9'd62);
                        end else phase <= RESULT;
                    end
                    QP_UNARY: begin
                        if (saved_bin && unary_count < 52) begin
                            unary_count <= unary_count + 1'b1;
                            decision(QP_UNARY, 9'd63);
                        end else begin
                            if (saved_bin || unary_count == 51) result_error <= 1;
                            else begin
                                result_qp_delta <= delta;
                                result_qp_y <= wrapped_qp;
                            end
                            phase <= RESULT;
                        end
                    end
                    default: phase <= RESULT;
                endcase
            end
            RESULT: if (result_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
