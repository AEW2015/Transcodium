// I-slice mb_type and optional I_NxN transform_size_8x8_flag.
// The context bank accepts each update before the next bin can be requested.
module avc_cabac_i_mb_type (
    input  logic        clk, rst,
    input  logic        mb_valid,
    output logic        mb_ready,
    input  logic [15:0] mb_address,
    input  logic        mb_transform_8x8_allowed,
    input  logic        left_available, left_i16_or_pcm, left_transform_8x8,
    input  logic        top_available, top_i16_or_pcm, top_transform_8x8,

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
    output logic [4:0]  result_mb_type,
    output logic        result_transform_8x8, result_error,
    output logic        result_cbp_valid,
    output logic [1:0]  result_intra16_mode, result_cbp_chroma,
    output logic [3:0]  result_cbp_luma
);
    typedef enum logic [2:0] {IDLE, LOOKUP, CONTEXT, COMMAND, RESPONSE, UPDATE, RESULT} phase_t;
    typedef enum logic [2:0] {TYPE_BIN, PCM_BIN, LUMA_CBP, CHROMA_PRESENT, CHROMA_HIGH,
                              PRED_HIGH, PRED_LOW, TX_SIZE} syntax_bin_t;
    phase_t phase;
    syntax_bin_t syntax_bin;
    logic saved_bin, transform_8x8_allowed;
    logic [8:0] transform_context;

    assign mb_ready = !rst && phase == IDLE;
    assign lookup_valid = !rst && phase == LOOKUP;
    assign context_ready = !rst && phase == CONTEXT;
    assign update_valid = !rst && phase == UPDATE;
    assign update_index = lookup_index;
    assign cmd_valid = !rst && phase == COMMAND;
    assign cmd_mode = syntax_bin == PCM_BIN ? 2'd2 : 2'd0;
    assign rsp_ready = !rst && phase == RESPONSE;
    assign result_valid = !rst && phase == RESULT;

    task automatic decision(input syntax_bin_t use_bin, input logic [8:0] index);
        syntax_bin <= use_bin;
        lookup_index <= index;
        phase <= LOOKUP;
    endtask

    task automatic finish_bin(input logic bin_value);
        case (syntax_bin)
            TYPE_BIN: begin
                if (bin_value) begin
                    syntax_bin <= PCM_BIN;
                    cmd_state <= 0;
                    cmd_mps <= 0;
                    phase <= COMMAND;
                end else if (transform_8x8_allowed) decision(TX_SIZE, transform_context);
                else phase <= RESULT;
            end
            PCM_BIN: begin
                if (bin_value) begin
                    result_mb_type <= 25;
                    phase <= RESULT;
                end else decision(LUMA_CBP, 9'd6);
            end
            LUMA_CBP: begin
                result_cbp_luma <= {4{bin_value}};
                decision(CHROMA_PRESENT, 9'd7);
            end
            CHROMA_PRESENT: begin
                if (bin_value) decision(CHROMA_HIGH, 9'd8);
                else decision(PRED_HIGH, 9'd9);
            end
            CHROMA_HIGH: begin
                result_cbp_chroma <= bin_value ? 2'd2 : 2'd1;
                decision(PRED_HIGH, 9'd9);
            end
            PRED_HIGH: begin
                result_intra16_mode[1] <= bin_value;
                decision(PRED_LOW, 9'd10);
            end
            PRED_LOW: begin
                result_intra16_mode[0] <= bin_value;
                result_mb_type <= 5'd1 + (result_cbp_luma != 0 ? 5'd12 : 5'd0) +
                                  {1'b0, result_cbp_chroma, 2'b00} + {3'b0, result_intra16_mode[1], bin_value};
                result_cbp_valid <= 1;
                phase <= RESULT;
            end
            TX_SIZE: begin
                result_transform_8x8 <= bin_value;
                phase <= RESULT;
            end
            default: phase <= RESULT;
        endcase
    endtask

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
            syntax_bin <= TYPE_BIN;
            saved_bin <= 0;
            transform_8x8_allowed <= 0;
            transform_context <= 0;
            lookup_index <= 0;
            update_state <= 0;
            update_mps <= 0;
            cmd_state <= 0;
            cmd_mps <= 0;
            result_address <= 0;
            result_mb_type <= 0;
            result_transform_8x8 <= 0;
            result_error <= 0;
            result_cbp_valid <= 0;
            result_intra16_mode <= 0;
            result_cbp_chroma <= 0;
            result_cbp_luma <= 0;
        end else case (phase)
            IDLE: if (mb_valid) begin
                result_address <= mb_address;
                result_mb_type <= 0;
                result_transform_8x8 <= 0;
                result_error <= 0;
                result_cbp_valid <= 0;
                result_intra16_mode <= 0;
                result_cbp_chroma <= 0;
                result_cbp_luma <= 0;
                transform_8x8_allowed <= mb_transform_8x8_allowed;
                transform_context <= 9'd399 + {8'b0, left_available && left_transform_8x8} +
                                     {8'b0, top_available && top_transform_8x8};
                decision(TYPE_BIN, 9'd3 + {8'b0, left_available && left_i16_or_pcm} +
                                          {8'b0, top_available && top_i16_or_pcm});
            end
            LOOKUP: if (lookup_ready) phase <= CONTEXT;
            CONTEXT: if (context_valid) begin
                cmd_state <= context_state;
                cmd_mps <= context_mps;
                phase <= COMMAND;
            end
            COMMAND: if (cmd_ready) phase <= RESPONSE;
            RESPONSE: if (rsp_valid) begin
                if (rsp_error || (rsp_context_valid != (syntax_bin != PCM_BIN))) begin
                    result_error <= 1;
                    phase <= RESULT;
                end else if (syntax_bin == PCM_BIN) begin
                    finish_bin(rsp_bin);
                end else begin
                    saved_bin <= rsp_bin;
                    update_state <= rsp_state;
                    update_mps <= rsp_mps;
                    phase <= UPDATE;
                end
            end
            UPDATE: if (update_ready) finish_bin(saved_bin);
            RESULT: if (result_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
