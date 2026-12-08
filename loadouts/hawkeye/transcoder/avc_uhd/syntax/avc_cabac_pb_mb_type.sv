// Coded P/B mb_type after mb_skip_flag=0. Table 7-13 and 7-14 geometry.
// Partition mode codes: none=0, list0=1, list1=2, bi=3, direct=4, sub_mb_type=5.
module avc_cabac_pb_mb_type (
    input  logic        clk, rst,
    input  logic        mb_valid,
    output logic        mb_ready,
    input  logic [15:0] mb_address,
    input  logic [3:0]  mb_slice_type,
    input  logic        left_available, left_direct, top_available, top_direct,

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
    output logic        result_error, result_intra, result_subtypes,
    output logic [5:0]  result_mb_type,
    output logic [4:0]  result_intra_type,
    output logic [1:0]  result_intra16_mode, result_i16_cbp_chroma,
    output logic [3:0]  result_i16_cbp_luma,
    output logic [2:0]  result_parts,
    output logic [4:0]  result_part_width, result_part_height,
    output logic [2:0]  result_part_mode0, result_part_mode1
);
    localparam logic [2:0] NONE = 0, L0 = 1, L1 = 2, BI = 3, DIRECT = 4, SUB = 5;
    typedef enum logic [2:0] {IDLE, LOOKUP, CONTEXT, COMMAND, RESPONSE, UPDATE, RESULT} phase_t;
    typedef enum logic [3:0] {P_HEAD, P_SHAPE, P_FULL, P_SPLIT, B_HEAD, B_SHORT, B_SINGLE,
        B_CODE, B_EXTRA, I_HEAD, I_PCM, I_LUMA, I_CHROMA, I_CHROMA_HIGH, I_PRED_HIGH, I_PRED_LOW} bin_t;
    phase_t phase;
    bin_t bin_select;
    logic saved_bin, is_b, is_p, active_b;
    logic [2:0] b_prefix;
    logic [1:0] b_suffix_index;
    logic [3:0] b_code;
    logic [8:0] embedded_base;
    logic [5:0] intra_offset;

    assign is_p = mb_slice_type == 0 || mb_slice_type == 5;
    assign is_b = mb_slice_type == 1 || mb_slice_type == 6;
    assign mb_ready = !rst && phase == IDLE;
    assign lookup_valid = !rst && phase == LOOKUP;
    assign context_ready = !rst && phase == CONTEXT;
    assign update_valid = !rst && phase == UPDATE;
    assign update_index = lookup_index;
    assign cmd_valid = !rst && phase == COMMAND;
    assign cmd_mode = bin_select == I_PCM ? 2'd2 : 2'd0;
    assign rsp_ready = !rst && phase == RESPONSE;
    assign result_valid = !rst && phase == RESULT;
    assign b_code = {b_prefix, saved_bin};
    assign embedded_base = active_b ? 9'd32 : 9'd17;
    assign intra_offset = active_b ? 6'd23 : 6'd5;

    always_comb begin
        result_parts = 0;
        result_part_width = 0;
        result_part_height = 0;
        result_part_mode0 = NONE;
        result_part_mode1 = NONE;
        result_subtypes = 0;
        if (!result_error && !result_intra) begin
            if (active_b && result_mb_type == 0) begin
                // Direct has no signaled whole-MB partitions. Its inference
                // operates on 8x8 positions and has no ref_idx/mvd syntax here.
                result_part_width = 8;
                result_part_height = 8;
                result_part_mode0 = DIRECT;
            end else if (result_mb_type == (active_b ? 6'd22 : 6'd3)) begin
                result_parts = 4;
                result_part_width = 8;
                result_part_height = 8;
                result_part_mode0 = SUB;
                result_subtypes = 1;
            end else if (active_b ? result_mb_type <= 3 : result_mb_type == 0) begin
                result_parts = 1;
                result_part_width = 16;
                result_part_height = 16;
                result_part_mode0 = active_b ? result_mb_type[2:0] : L0;
            end else begin
                result_parts = 2;
                if (active_b ? result_mb_type[0] : result_mb_type == 2) begin
                    result_part_width = 8;
                    result_part_height = 16;
                end else begin
                    result_part_width = 16;
                    result_part_height = 8;
                end
                if (active_b) begin
                    case (result_mb_type[5:1])
                         2: {result_part_mode0, result_part_mode1} = {L0,L0};
                         3: {result_part_mode0, result_part_mode1} = {L1,L1};
                         4: {result_part_mode0, result_part_mode1} = {L0,L1};
                         5: {result_part_mode0, result_part_mode1} = {L1,L0};
                         6: {result_part_mode0, result_part_mode1} = {L0,BI};
                         7: {result_part_mode0, result_part_mode1} = {L1,BI};
                         8: {result_part_mode0, result_part_mode1} = {BI,L0};
                         9: {result_part_mode0, result_part_mode1} = {BI,L1};
                        10: {result_part_mode0, result_part_mode1} = {BI,BI};
                        default: ;
                    endcase
                end else begin
                    result_part_mode0 = L0;
                    result_part_mode1 = L0;
                end
            end
        end
    end

    task automatic decision(input bin_t next_bin, input logic [8:0] index);
        bin_select <= next_bin;
        lookup_index <= index;
        phase <= LOOKUP;
    endtask

    task automatic finish_inter(input logic [5:0] mb_type);
        result_mb_type <= mb_type;
        phase <= RESULT;
    endtask

    task automatic finish_intra(input logic [4:0] mb_type);
        result_intra_type <= mb_type;
        result_mb_type <= intra_offset + {1'b0, mb_type};
        phase <= RESULT;
    endtask

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
            bin_select <= P_HEAD;
            saved_bin <= 0;
            active_b <= 0;
            b_prefix <= 0;
            b_suffix_index <= 0;
            lookup_index <= 0;
            update_state <= 0;
            update_mps <= 0;
            cmd_state <= 0;
            cmd_mps <= 0;
            result_address <= 0;
            result_error <= 0;
            result_intra <= 0;
            result_mb_type <= 0;
            result_intra_type <= 0;
            result_intra16_mode <= 0;
            result_i16_cbp_chroma <= 0;
            result_i16_cbp_luma <= 0;
        end else case (phase)
            IDLE: if (mb_valid) begin
                active_b <= is_b;
                result_address <= mb_address;
                result_error <= !(is_p || is_b);
                result_intra <= 0;
                result_mb_type <= 0;
                result_intra_type <= 0;
                result_intra16_mode <= 0;
                result_i16_cbp_chroma <= 0;
                result_i16_cbp_luma <= 0;
                if (is_b) decision(B_HEAD, 9'd27 + {8'b0, left_available && !left_direct} +
                                                    {8'b0, top_available && !top_direct});
                else if (is_p) decision(P_HEAD, 9'd14);
                else phase <= RESULT;
            end
            LOOKUP: if (lookup_ready) phase <= CONTEXT;
            CONTEXT: if (context_valid) begin
                cmd_state <= context_state;
                cmd_mps <= context_mps;
                phase <= COMMAND;
            end
            COMMAND: if (cmd_ready) phase <= RESPONSE;
            RESPONSE: if (rsp_valid) begin
                if (rsp_error || (rsp_context_valid != (bin_select != I_PCM))) begin
                    result_error <= 1;
                    phase <= RESULT;
                end else if (bin_select == I_PCM) begin
                    if (rsp_bin) finish_intra(5'd25);
                    else decision(I_LUMA, embedded_base + 9'd1);
                end else begin
                    saved_bin <= rsp_bin;
                    update_state <= rsp_state;
                    update_mps <= rsp_mps;
                    phase <= UPDATE;
                end
            end
            UPDATE: if (update_ready) begin
                case (bin_select)
                    P_HEAD: begin
                        if (saved_bin) begin
                            result_intra <= 1;
                            decision(I_HEAD, embedded_base);
                        end else decision(P_SHAPE, 9'd15);
                    end
                    P_SHAPE: if (saved_bin) decision(P_SPLIT, 9'd17); else decision(P_FULL, 9'd16);
                    P_FULL: finish_inter(saved_bin ? 6'd3 : 6'd0);
                    P_SPLIT: finish_inter(saved_bin ? 6'd1 : 6'd2);
                    B_HEAD: if (saved_bin) decision(B_SHORT, 9'd30); else finish_inter(6'd0);
                    B_SHORT: begin
                        if (saved_bin) begin
                            b_prefix <= 0;
                            b_suffix_index <= 0;
                            decision(B_CODE, 9'd31);
                        end else decision(B_SINGLE, 9'd32);
                    end
                    B_SINGLE: finish_inter(saved_bin ? 6'd2 : 6'd1);
                    B_CODE: begin
                        if (b_suffix_index != 3) begin
                            b_prefix <= {b_prefix[1:0], saved_bin};
                            b_suffix_index <= b_suffix_index + 1'b1;
                            decision(B_CODE, 9'd32);
                        end else if (b_code < 8) begin
                            finish_inter(6'd3 + {2'b0, b_code});
                        end else case (b_code)
                            13: begin
                                result_intra <= 1;
                                decision(I_HEAD, embedded_base);
                            end
                            14: finish_inter(6'd11);
                            15: finish_inter(6'd22);
                            default: begin
                                b_prefix <= b_code[2:0];
                                decision(B_EXTRA, 9'd32);
                            end
                        endcase
                    end
                    B_EXTRA: finish_inter({2'b01, b_prefix, saved_bin} - 6'd4);
                    I_HEAD: begin
                        if (saved_bin) begin
                            bin_select <= I_PCM;
                            cmd_state <= 0;
                            cmd_mps <= 0;
                            phase <= COMMAND;
                        end else finish_intra(5'd0);
                    end
                    I_LUMA: begin
                        result_i16_cbp_luma <= {4{saved_bin}};
                        decision(I_CHROMA, embedded_base + 9'd2);
                    end
                    I_CHROMA: begin
                        if (saved_bin) decision(I_CHROMA_HIGH, embedded_base + 9'd2);
                        else decision(I_PRED_HIGH, embedded_base + 9'd3);
                    end
                    I_CHROMA_HIGH: begin
                        result_i16_cbp_chroma <= saved_bin ? 2'd2 : 2'd1;
                        decision(I_PRED_HIGH, embedded_base + 9'd3);
                    end
                    I_PRED_HIGH: begin
                        result_intra16_mode[1] <= saved_bin;
                        decision(I_PRED_LOW, embedded_base + 9'd3);
                    end
                    I_PRED_LOW: begin
                        result_intra16_mode[0] <= saved_bin;
                        finish_intra(5'd1 + (result_i16_cbp_luma[0] ? 5'd12 : 5'd0) +
                                     {1'b0, result_i16_cbp_chroma, 2'b00} +
                                     {3'b0, result_intra16_mode[1], saved_bin});
                    end
                    default: phase <= RESULT;
                endcase
            end
            RESULT: if (result_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
