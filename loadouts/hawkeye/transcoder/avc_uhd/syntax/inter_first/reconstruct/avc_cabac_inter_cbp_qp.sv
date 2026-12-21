// Progressive 8-bit 4:2:0 inter syntax after motion, before residual coefficients.
module avc_cabac_inter_cbp_qp (
    input logic clk, rst,
    input logic in_valid,
    output logic in_ready,
    input logic left_available, top_available, left_pcm, top_pcm,
    input logic [1:0] left_luma_right_edge, top_luma_bottom_edge,
    input logic [1:0] left_chroma_pattern, top_chroma_pattern,
    input logic left_transform_8x8, top_transform_8x8, transform_allowed,
    input logic [5:0] previous_qp,
    input logic previous_delta_nonzero,

    output logic bin_req_valid,
    input logic bin_req_ready,
    output logic [1:0] bin_req_mode,
    output logic [8:0] bin_req_context,
    input logic bin_rsp_valid,
    output logic bin_rsp_ready,
    input logic bin_rsp_value, bin_rsp_error,

    output logic out_valid,
    input logic out_ready,
    output logic [3:0] luma_pattern,
    output logic [1:0] chroma_pattern,
    output logic transform_8x8,
    output logic [5:0] qp,
    output logic signed [6:0] qp_delta,
    output logic out_error
);
    typedef enum logic [1:0] {IDLE, REQUEST, RESPONSE, OUTPUT} phase_t;
    typedef enum logic [2:0] {LUMA, CHROMA_PRESENT, CHROMA_HIGH, TRANSFORM, QP_FIRST, QP_REST} bin_kind_t;
    phase_t phase;
    bin_kind_t kind;

    logic [1:0] luma_index, left_c, top_c;
    logic left_bottom_clear, top_right_clear;
    logic [8:0] present_context, high_context, transform_context, first_qp_context;
    logic [5:0] unary;
    logic saved_transform_allowed;
    logic signed [6:0] magnitude, delta;
    logic signed [7:0] qp_sum;

    assign in_ready = !rst && phase == IDLE;
    assign bin_req_valid = !rst && phase == REQUEST;
    assign bin_req_mode = 0;
    assign bin_rsp_ready = !rst && phase == RESPONSE;
    assign out_valid = !rst && phase == OUTPUT;
    assign left_c = left_available ? (left_pcm ? 2'd2 : left_chroma_pattern) : 2'd0;
    assign top_c = top_available ? (top_pcm ? 2'd2 : top_chroma_pattern) : 2'd0;
    assign magnitude = $signed({2'b0, unary[5:1]}) + $signed({6'b0, unary[0]});
    assign delta = unary[0] ? magnitude : -magnitude;
    assign qp_sum = $signed({2'b0, qp}) + 8'(delta);

    task automatic request(input bin_kind_t next_kind, input logic [8:0] index);
        kind <= next_kind;
        bin_req_context <= index;
        phase <= REQUEST;
    endtask

    task automatic finish_pattern(input logic chroma_present);
        if (luma_pattern != 0 && saved_transform_allowed) request(TRANSFORM, transform_context);
        else if (luma_pattern != 0 || chroma_present) request(QP_FIRST, first_qp_context);
        else phase <= OUTPUT;
    endtask

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
        end else case (phase)
            IDLE: if (in_valid) begin
                luma_index <= 0;
                luma_pattern <= 0;
                chroma_pattern <= 0;
                transform_8x8 <= 0;
                qp <= previous_qp;
                qp_delta <= 0;
                out_error <= previous_qp > 51;
                left_bottom_clear <= left_available && !left_pcm && !left_luma_right_edge[1];
                top_right_clear <= top_available && !top_pcm && !top_luma_bottom_edge[1];
                present_context <= 9'd77 + 9'(left_c != 0) + {7'b0, top_c != 0, 1'b0};
                high_context <= 9'd81 + 9'(left_c == 2) + {7'b0, top_c == 2, 1'b0};
                transform_context <= 9'd399 + 9'(left_available && left_transform_8x8) +
                                              9'(top_available && top_transform_8x8);
                first_qp_context <= 9'd60 + 9'(previous_delta_nonzero);
                saved_transform_allowed <= transform_allowed;
                if (previous_qp > 51) phase <= OUTPUT;
                else request(LUMA, 9'd73 + 9'(left_available && !left_pcm && !left_luma_right_edge[0]) +
                                           {7'b0, top_available && !top_pcm && !top_luma_bottom_edge[0], 1'b0});
            end
            REQUEST: if (bin_req_ready) phase <= RESPONSE;
            RESPONSE: if (bin_rsp_valid) begin
                if (bin_rsp_error) begin
                    out_error <= 1;
                    phase <= OUTPUT;
                end else case (kind)
                    LUMA: begin
                        luma_pattern[luma_index] <= bin_rsp_value;
                        luma_index <= luma_index + 1'b1;
                        case (luma_index)
                            0: request(LUMA, 9'd73 + 9'(!bin_rsp_value) + {7'b0, top_right_clear, 1'b0});
                            1: request(LUMA, 9'd73 + 9'(left_bottom_clear) + {7'b0, !luma_pattern[0], 1'b0});
                            2: request(LUMA, 9'd73 + 9'(!bin_rsp_value) + {7'b0, !luma_pattern[1], 1'b0});
                            default: request(CHROMA_PRESENT, present_context);
                        endcase
                    end
                    CHROMA_PRESENT: begin
                        if (bin_rsp_value) request(CHROMA_HIGH, high_context);
                        else finish_pattern(0);
                    end
                    CHROMA_HIGH: begin
                        chroma_pattern <= bin_rsp_value ? 2'd2 : 2'd1;
                        finish_pattern(1);
                    end
                    TRANSFORM: begin
                        transform_8x8 <= bin_rsp_value;
                        request(QP_FIRST, first_qp_context);
                    end
                    QP_FIRST: begin
                        if (bin_rsp_value) begin
                            unary <= 1;
                            request(QP_REST, 9'd62);
                        end else phase <= OUTPUT;
                    end
                    QP_REST: begin
                        if (bin_rsp_value && unary < 52) begin
                            unary <= unary + 1'b1;
                            request(QP_REST, 9'd63);
                        end else begin
                            out_error <= bin_rsp_value || unary == 51;
                            qp_delta <= delta;
                            qp <= 6'(qp_sum < 0 ? qp_sum + 8'sd52 : qp_sum > 51 ? qp_sum - 8'sd52 : qp_sum);
                            phase <= OUTPUT;
                        end
                    end
                    default: begin
                        out_error <= 1;
                        phase <= OUTPUT;
                    end
                endcase
            end
            OUTPUT: if (out_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
