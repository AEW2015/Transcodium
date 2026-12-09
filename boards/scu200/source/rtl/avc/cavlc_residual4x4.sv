// Compatible interface for the original scan-ordered luma proof.
module cavlc_residual4x4 (
    input  logic         clk,
    input  logic         reset,
    input  logic         block_valid,
    output logic         block_ready,
    input  logic [191:0] coefficients,
    input  logic         left_available,
    input  logic [4:0]   left_total_coeff,
    input  logic         above_available,
    input  logic [4:0]   above_total_coeff,
    output logic         bit_valid,
    input  logic         bit_ready,
    output logic         bit_data,
    output logic         done,
    input  logic         done_ready,
    output logic [4:0]   total_coeff
);
    cavlc_residual_core residual (.block_kind(2'd0), .*);
endmodule

// block_kind selects regular 4x4 (0), chroma AC (1), or chroma 2x2 DC (2).
// AC inputs omit DC and DC inputs place the four levels at the low end.
module cavlc_residual_core #(
    parameter int SCAN_LANES = 1
) (
    input  logic         clk,
    input  logic         reset,
    input  logic         block_valid,
    output logic         block_ready,
    input  logic [1:0]   block_kind,
    input  logic [191:0] coefficients,
    input  logic         left_available,
    input  logic [4:0]   left_total_coeff,
    input  logic         above_available,
    input  logic [4:0]   above_total_coeff,
    output logic         bit_valid,
    input  logic         bit_ready,
    output logic         bit_data,
    output logic         done,
    input  logic         done_ready,
    output logic [4:0]   total_coeff
);
    import avc_cavlc_tables::*;

    typedef enum logic [3:0] {
        IDLE, SCAN, TRAILING, TOKEN, SIGNS, LEVELS, ZEROS, RUNS, EMIT, DONE
    } state_t;
    state_t state, after_emit;

    logic [191:0] scan_coefficients;
    logic signed [11:0] levels [0:15];
    logic [3:0] runs [0:15];
    logic [3:0] scan_index, last_scan_index, level_index, zeros_pending, total_zeros, zeros_left;
    logic [4:0] block_size;
    logic chroma_dc;
    logic [4:0] levels_left;
    logic [1:0] group, trailing, signs;
    logic [2:0] suffix_length;
    logic first_level, last_sign;
    logic [27:0] pending_code;
    logic [4:0] remaining;

    logic [5:0] nc_sum;
    logic [4:0] nc;
    int signed level_value;
    int unsigned abs_level, level_code, prefix, suffix_bits, suffix_value;
    logic [2:0] next_suffix_length, next_run_group;
    logic [27:0] level_word;
    logic [4:0] level_word_length;
    word_t token_word, zeros_word, run_before_word;

    assign block_ready = state == IDLE;
    assign bit_valid = state == EMIT;
    assign bit_data = bit_valid && pending_code[remaining-1'b1];
    assign done = state == DONE;
    assign nc_sum = {1'b0, left_total_coeff} + {1'b0, above_total_coeff} + 6'd1;
    assign nc = left_available && above_available ? nc_sum[5:1] :
                left_available ? left_total_coeff :
                above_available ? above_total_coeff : 5'd0;
    assign level_value = int'(levels[level_index]);
    assign abs_level = level_value < 0 ? -level_value : level_value;

    assign token_word = chroma_dc ? chroma_dc_coeff_token_word(1'b0, {total_coeff[2:0], trailing}) :
                        coeff_token_word(group, {total_coeff, trailing});
    assign zeros_word = chroma_dc ? chroma_dc_total_zeros_word(2'(total_coeff - 5'd1), total_zeros[1:0]) :
                        total_zeros_word(4'(total_coeff - 5'd1), total_zeros);
    assign next_run_group = zeros_left >= 4'd7 ? 3'd6 : 3'(zeros_left) - 3'd1;
    assign last_sign = levels[level_index] < 0;
    assign run_before_word = run_word(next_run_group, runs[level_index]);

    always_comb begin
        // The first nontrailing magnitude is at least two when trailing < 3.
        level_code = (abs_level << 1) - (level_value < 0 ? 1 : 2);
        if (first_level && trailing < 3)
            level_code = level_code - 2;
        prefix = level_code >> suffix_length;
        suffix_bits = int'(suffix_length);
        suffix_value = level_code & ((1 << suffix_bits) - 1);
        if (suffix_length == 0 && level_code >= 14 && level_code < 30) begin
            prefix = 14;
            suffix_bits = 4;
            suffix_value = level_code - 14;
        end else if (prefix >= 15) begin
            // Signed 12-bit inputs fit the 12-bit prefix-15 escape.
            prefix = 15;
            suffix_bits = 12;
            suffix_value = level_code - (suffix_length == 0 ? 30 : (15 << suffix_length));
        end
        level_word = 28'((1 << suffix_bits) | suffix_value);
        level_word_length = 5'(prefix + 1 + suffix_bits);
        next_suffix_length = suffix_length == 0 ? 3'd1 : suffix_length;
        if (next_suffix_length < 6 && abs_level > (3 << (next_suffix_length - 1'b1)))
            next_suffix_length = next_suffix_length + 1'b1;
    end

    task automatic emit(
        input logic [27:0] code,
        input logic [4:0] length,
        input state_t following
    );
        pending_code <= code;
        remaining <= length;
        after_emit <= following;
        state <= EMIT;
    endtask

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            after_emit <= IDLE;
            remaining <= 0;
            total_coeff <= 0;
        end else case (state)
            IDLE: if (block_valid) begin
                scan_coefficients <= coefficients;
                chroma_dc <= block_kind == 2'd2;
                case (block_kind)
                    2'd1: begin block_size <= 5'd15; last_scan_index <= 4'd14; end
                    2'd2: begin block_size <= 5'd4;  last_scan_index <= 4'd3; end
                    default: begin block_size <= 5'd16; last_scan_index <= 4'd15; end
                endcase
                scan_index <= 0;
                total_coeff <= 0;
                zeros_pending <= 0;
                total_zeros <= 0;
                trailing <= 0;
                first_level <= 1;
                if (nc < 2) group <= 0;
                else if (nc < 4) group <= 1;
                else if (nc < 8) group <= 2;
                else group <= 3;
                state <= SCAN;
            end
            SCAN: begin : gather
                logic [4:0] count, position;
                logic [3:0] pending, accumulated;
                logic signed [11:0] value;
                count = total_coeff;
                pending = zeros_pending;
                accumulated = total_zeros;
                for (int lane = 0; lane < SCAN_LANES; lane++) begin
                    position = {1'b0, scan_index} + 5'(lane);
                    if (position <= {1'b0, last_scan_index}) begin
                        value = scan_coefficients[12 * position[3:0] +: 12];
                        if (value == 0) pending = pending + 1'b1;
                        else begin
                            levels[count[3:0]] <= value;
                            runs[count[3:0]] <= pending;
                            count = count + 1'b1;
                            accumulated = accumulated + pending;
                            pending = 0;
                        end
                    end
                end
                zeros_pending <= pending;
                total_coeff <= count;
                total_zeros <= accumulated;
                if ({1'b0, scan_index} + 5'(SCAN_LANES) > {1'b0, last_scan_index})
                    state <= TRAILING;
                else scan_index <= scan_index + 4'(SCAN_LANES);
            end
            TRAILING: begin
                if (total_coeff > {3'd0, trailing} && trailing != 3 &&
                    (levels[4'(total_coeff - {3'd0, trailing} - 5'd1)] == 12'sd1 ||
                     levels[4'(total_coeff - {3'd0, trailing} - 5'd1)] == -12'sd1)) begin
                    trailing <= trailing + 1'b1;
                end else begin
                    levels_left <= total_coeff;
                    level_index <= 4'(total_coeff - 5'd1);
                    signs <= trailing;
                    suffix_length <= (total_coeff > 10 && trailing < 3) ? 3'd1 : 3'd0;
                    state <= TOKEN;
                end
            end
            TOKEN: begin
                if (total_coeff == 0)
                    emit({22'd0, token_word.code}, token_word.count, DONE);
                else if (trailing != 0)
                    emit({22'd0, token_word.code}, token_word.count, SIGNS);
                else
                    emit({22'd0, token_word.code}, token_word.count, LEVELS);
            end
            SIGNS: begin
                signs <= signs - 1'b1;
                level_index <= level_index - 1'b1;
                levels_left <= levels_left - 1'b1;
                if (levels_left == 1)
                    emit({27'd0, last_sign}, 5'd1, ZEROS);
                else if (signs == 1)
                    emit({27'd0, last_sign}, 5'd1, LEVELS);
                else
                    emit({27'd0, last_sign}, 5'd1, SIGNS);
            end
            LEVELS: begin
                first_level <= 0;
                suffix_length <= next_suffix_length;
                level_index <= level_index - 1'b1;
                levels_left <= levels_left - 1'b1;
                emit(level_word, level_word_length, levels_left == 1 ? ZEROS : LEVELS);
            end
            ZEROS: begin
                level_index <= 4'(total_coeff - 5'd1);
                zeros_left <= total_zeros;
                if (total_coeff == block_size) state <= DONE;
                else emit({22'd0, zeros_word.code}, zeros_word.count, RUNS);
            end
            RUNS: begin
                if (level_index == 0 || zeros_left == 0) begin
                    state <= DONE;
                end else begin
                    zeros_left <= zeros_left - runs[level_index];
                    level_index <= level_index - 1'b1;
                    emit({22'd0, run_before_word.code}, run_before_word.count, RUNS);
                end
            end
            EMIT: if (bit_ready) begin
                remaining <= remaining - 1'b1;
                if (remaining == 1) state <= after_emit;
            end
            DONE: if (done_ready) state <= IDLE;
            default: state <= IDLE;
        endcase
    end
endmodule
