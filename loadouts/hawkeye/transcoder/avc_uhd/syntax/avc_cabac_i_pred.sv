// Intra macroblock prediction syntax after mb_type/transform_size_8x8_flag.
// Available non-NxN neighbor mode inputs use DC (2). An unavailable neighbor
// forces DC for that prediction, even when the other neighbor is available.
module avc_cabac_i_pred (
    input  logic        clk, rst,
    input  logic        mb_valid,
    output logic        mb_ready,
    input  logic [15:0] mb_address,
    input  logic [4:0]  mb_type,
    input  logic        mb_transform_8x8,
    input  logic        left_available, top_available,
    input  logic [15:0] left_luma_modes, top_luma_modes,
    input  logic        left_nonzero_chroma, top_nonzero_chroma,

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
    output logic        result_error, result_luma_modes_valid,
    output logic [63:0] result_luma_modes,
    output logic [1:0]  result_chroma_mode
);
    typedef enum logic [2:0] {IDLE, LOOKUP, CONTEXT, COMMAND, RESPONSE, UPDATE, RESULT} phase_t;
    typedef enum logic [1:0] {LUMA_PREV, LUMA_REM, CHROMA_PRESENT, CHROMA_REM} syntax_bin_t;
    phase_t phase;
    syntax_bin_t syntax_bin;
    logic transform_8x8, saved_bin, left_present, top_present;
    logic [15:0] left_modes, top_modes;
    logic [3:0] block_index;
    logic [1:0] x, y, left_x, top_y, rem_bit;
    logic [1:0] chroma;
    logic [1:0] rem_mode;
    logic [8:0] chroma_context, first_chroma_context;
    logic [3:0] left_mode, top_mode, predicted_mode, reconstructed_mode;

    assign mb_ready = !rst && phase == IDLE;
    assign lookup_valid = !rst && phase == LOOKUP;
    assign context_ready = !rst && phase == CONTEXT;
    assign update_valid = !rst && phase == UPDATE;
    assign update_index = lookup_index;
    assign cmd_valid = !rst && phase == COMMAND;
    assign cmd_mode = 2'd0;
    assign rsp_ready = !rst && phase == RESPONSE;
    assign result_valid = !rst && phase == RESULT;

    // x/y index a raster of 4x4 blocks. An 8x8 mode fills a 2x2 quadrant.
    assign x = transform_8x8 ? {block_index[0], 1'b0} : {block_index[2], block_index[0]};
    assign y = transform_8x8 ? {block_index[1], 1'b0} : {block_index[3], block_index[1]};
    assign left_x = x - 1'b1;
    assign top_y = y - 1'b1;
    assign left_mode = x == 0 ? left_modes[{y, 2'b00} +: 4] :
                                result_luma_modes[{y, left_x, 2'b00} +: 4];
    assign top_mode = y == 0 ? top_modes[{x, 2'b00} +: 4] :
                               result_luma_modes[{top_y, x, 2'b00} +: 4];
    assign predicted_mode = ((x == 0 && !left_present) || (y == 0 && !top_present)) ? 4'd2 :
                            left_mode < top_mode ? left_mode : top_mode;
    assign reconstructed_mode = {1'b0, saved_bin, rem_mode} +
                                4'({1'b0, saved_bin, rem_mode} >= predicted_mode);
    assign first_chroma_context = 9'd64 + {8'b0, left_available && left_nonzero_chroma} +
                                          {8'b0, top_available && top_nonzero_chroma};

    task automatic decision(input syntax_bin_t use_bin, input logic [8:0] index);
        syntax_bin <= use_bin;
        lookup_index <= index;
        phase <= LOOKUP;
    endtask

    task automatic finish_luma(input logic [3:0] mode);
        result_luma_modes[{y, x, 2'b00} +: 4] <= mode;
        if (transform_8x8) begin
            result_luma_modes[{y, x[1], 1'b1, 2'b00} +: 4] <= mode;
            result_luma_modes[{y[1], 1'b1, x, 2'b00} +: 4] <= mode;
            result_luma_modes[{y[1], 1'b1, x[1], 1'b1, 2'b00} +: 4] <= mode;
        end
        if (block_index == (transform_8x8 ? 4'd3 : 4'd15)) begin
            result_luma_modes_valid <= 1;
            decision(CHROMA_PRESENT, chroma_context);
        end else begin
            block_index <= block_index + 1'b1;
            decision(LUMA_PREV, 9'd68);
        end
    endtask

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
            syntax_bin <= LUMA_PREV;
            saved_bin <= 0;
            transform_8x8 <= 0;
            left_present <= 0;
            top_present <= 0;
            left_modes <= 0;
            top_modes <= 0;
            block_index <= 0;
            rem_bit <= 0;
            rem_mode <= 0;
            chroma <= 0;
            chroma_context <= 0;
            lookup_index <= 0;
            update_state <= 0;
            update_mps <= 0;
            cmd_state <= 0;
            cmd_mps <= 0;
            result_address <= 0;
            result_error <= 0;
            result_luma_modes_valid <= 0;
            result_luma_modes <= 0;
            result_chroma_mode <= 0;
        end else case (phase)
            IDLE: if (mb_valid) begin
                result_address <= mb_address;
                result_error <= mb_type >= 25;
                result_luma_modes_valid <= 0;
                result_luma_modes <= 0;
                result_chroma_mode <= 0;
                transform_8x8 <= mb_transform_8x8;
                left_present <= left_available;
                top_present <= top_available;
                left_modes <= left_luma_modes;
                top_modes <= top_luma_modes;
                block_index <= 0;
                chroma_context <= first_chroma_context;
                if (mb_type == 0) decision(LUMA_PREV, 9'd68);
                else if (mb_type < 25) decision(CHROMA_PRESENT, first_chroma_context);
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
                if (rsp_error || !rsp_context_valid) begin
                    result_error <= 1;
                    result_luma_modes_valid <= 0;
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
                    LUMA_PREV: begin
                        if (saved_bin) finish_luma(predicted_mode);
                        else begin
                            rem_bit <= 0;
                            rem_mode <= 0;
                            decision(LUMA_REM, 9'd69);
                        end
                    end
                    LUMA_REM: begin
                        if (rem_bit == 2) finish_luma(reconstructed_mode);
                        else begin
                            rem_mode[rem_bit[0]] <= saved_bin;
                            rem_bit <= rem_bit + 1'b1;
                            decision(LUMA_REM, 9'd69);
                        end
                    end
                    CHROMA_PRESENT: begin
                        if (saved_bin) begin
                            chroma <= 1;
                            decision(CHROMA_REM, 9'd67);
                        end else phase <= RESULT;
                    end
                    CHROMA_REM: begin
                        if (saved_bin && chroma == 1) begin
                            chroma <= 2;
                            decision(CHROMA_REM, 9'd67);
                        end else begin
                            result_chroma_mode <= chroma + {1'b0, saved_bin};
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
