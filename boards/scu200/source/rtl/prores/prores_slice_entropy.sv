`timescale 1ns/1ps

// One progressive ProRes slice-plane coefficient stream. A common reservoir
// preserves the bit cursor between the last DC and the first AC word.
module prores_slice_entropy #(parameter bit RETIME_WORD_DECODER = 0) (
    input logic clk, reset,
    input logic start_valid,
    input logic [2:0] log2_blocks,
    output logic start_ready,
    input logic in_valid, in_last,
    input logic [2:0] in_bytes,
    input logic [31:0] in_data,
    output logic in_ready,
    output logic coeff_valid, coeff_dc,
    input logic coeff_ready,
    output logic [4:0] coeff_block,
    output logic [5:0] coeff_scan_index, coeff_raster_index,
    output logic [10:0] coeff_run,
    output logic signed [15:0] coeff_value,
    output logic status_valid,
    input logic status_ready,
    output logic [1:0] status,
    output logic [9:0] dc_bits
);
    localparam logic [0:63][5:0] PROGRESSIVE_SCAN = {
         6'd0,  6'd1,  6'd8,  6'd9,  6'd2,  6'd3, 6'd10, 6'd11,
        6'd16, 6'd17, 6'd24, 6'd25, 6'd18, 6'd19, 6'd26, 6'd27,
         6'd4,  6'd5, 6'd12, 6'd20, 6'd13,  6'd6,  6'd7, 6'd14,
        6'd21, 6'd28, 6'd29, 6'd22, 6'd15, 6'd23, 6'd30, 6'd31,
        6'd32, 6'd33, 6'd40, 6'd48, 6'd41, 6'd34, 6'd35, 6'd42,
        6'd49, 6'd56, 6'd57, 6'd50, 6'd43, 6'd36, 6'd37, 6'd44,
        6'd51, 6'd58, 6'd59, 6'd52, 6'd45, 6'd38, 6'd39, 6'd46,
        6'd53, 6'd60, 6'd61, 6'd54, 6'd47, 6'd55, 6'd62, 6'd63
    };
    localparam logic [0:15][7:0] RUN_BOOKS = {
        8'h06, 8'h06, 8'h05, 8'h05, 8'h04, 8'h29, 8'h29, 8'h29,
        8'h29, 8'h28, 8'h28, 8'h28, 8'h28, 8'h28, 8'h28, 8'h4c
    };
    localparam logic [0:9][7:0] LEVEL_BOOKS = {
        8'h04, 8'h0a, 8'h05, 8'h06, 8'h04, 8'h28, 8'h28, 8'h28,
        8'h28, 8'h4c
    };

    typedef enum logic [2:0] {IDLE, DC, RUN, LEVEL, FINISH, RESULT} state_t;
    state_t state;
    logic end_seen, coeff_pending;
    logic [2:0] block_shift;
    logic [4:0] block_mask;
    logic [5:0] blocks, dc_read;
    logic [7:0] dc_book, run_book, level_book;
    logic [3:0] level_code;

    logic dc_pending, dc_overflow, prior_negative;
    logic [16:0] dc_code;
    logic [4:0] dc_index;
    logic signed [15:0] previous_dc;

    logic run_overflow, level_overflow, level_negative;
    logic [10:0] position, run_value;
    logic [11:0] position_limit;
    logic [14:0] level_minus_1;

    logic [31:0] lookahead;
    logic [5:0] valid_bits, word_bits, pop_bits;
    logic [30:0] word_code;
    logic [3:0] small_code;
    logic push_ready, pop_valid, pop_ready;
    logic word_valid, invalid_word, peek_end_seen, peek_empty_padding;
    logic has_sign, negative_ac;
    wire start_accept = start_valid && start_ready;
    wire active = state == DC || state == RUN || state == LEVEL;
    wire coeff_slot_free = !coeff_pending || coeff_ready;
    wire [7:0] codebook = state == DC ? dc_book :
                          state == LEVEL ? level_book : run_book;

    wire reduce_dc = state == DC && dc_pending && coeff_slot_free;
    wire want_dc = dc_read < blocks && (!dc_pending || reduce_dc);
    wire last_dc = 6'(dc_index) + 6'd1 == blocks;
    wire negative_dc = dc_index == 0 ? dc_code[0] :
                       dc_code != 0 && (prior_negative ^ dc_code[0]);
    wire [17:0] magnitude_dc = (18'(dc_code) + 18'd1) >> 1;
    wire signed [17:0] delta = negative_dc ? -$signed(magnitude_dc) :
                                                            $signed(magnitude_dc);
    wire signed [17:0] reconstructed = dc_index == 0 ? delta :
                                        18'($signed(previous_dc)) + delta;
    wire bad_dc = dc_overflow || reconstructed < -18'sd32768 ||
                                 reconstructed > 18'sd32767;

    wire [11:0] new_position = 12'(position) + 12'(run_value) + 1;
    wire bad_run = run_overflow || new_position >= position_limit;
    wire [15:0] magnitude_ac = 16'(level_minus_1) + 1;
    wire bad_level = coeff_pending && !coeff_dc &&
                     (level_overflow || (!level_negative && (&level_minus_1)));
    assign start_ready = state == IDLE;
    assign in_ready = active && !end_seen && push_ready;
    assign coeff_valid = coeff_pending && !bad_level;
    assign coeff_value = coeff_dc ? previous_dc :
                         level_negative ? -$signed(magnitude_ac) : $signed(magnitude_ac);
    assign status_valid = state == RESULT;

    prores_bit_reservoir reservoir (
        .clk, .reset(reset || start_accept),
        .push_valid(in_valid && active && !end_seen),
        .push_data(in_data), .push_bytes(in_bytes), .push_ready,
        .pop_valid, .pop_bits, .pop_ready, .lookahead, .valid_bits
    );

    if (RETIME_WORD_DECODER) begin : retimed_word
        logic prefix_valid, prefix_invalid, prefix_is_exp;
        logic [5:0] prefix_bits, prefix;
        logic peek_pending, saved_word_valid, saved_invalid_word, saved_end_seen;
        logic saved_has_sign, saved_is_exp, saved_empty_padding;
        logic [31:0] saved_lookahead;
        logic [5:0] saved_prefix;
        logic [7:0] saved_book;
        wire can_peek = active && (state != DC || want_dc) && (state != LEVEL || !bad_run);
        wire know_word = prefix_invalid || end_seen ||
                         (prefix_valid && (state != LEVEL || prefix_bits < valid_bits));
        wire retire_peek = (state == DC && want_dc) || state == RUN ||
                           (state == LEVEL && (!word_valid || !has_sign || coeff_slot_free || bad_run));

        assign word_valid = peek_pending && saved_word_valid;
        assign invalid_word = peek_pending && saved_invalid_word;
        assign peek_end_seen = peek_pending && saved_end_seen;
        assign peek_empty_padding = saved_empty_padding;
        assign has_sign = saved_has_sign;
        assign negative_ac = saved_lookahead[5'd31 - 5'(word_bits)];

        prores_word_prefix geometry (
            .lookahead, .valid_bits, .codebook, .word_valid(prefix_valid), .invalid_word(prefix_invalid),
            .word_bits(prefix_bits), .prefix, .is_exp(prefix_is_exp)
        );
        prores_word_value value_stage (
            .lookahead(saved_lookahead), .codebook(saved_book), .word_bits, .prefix(saved_prefix),
            .word_valid, .is_exp(saved_is_exp), .word_code, .small_code
        );

        // Refill can append behind this snapshot. Commit its registered length
        // before looking at a new prefix or changing the selected codebook.
        always_ff @(posedge clk) begin
            if (reset || !active || bad_level) begin
                peek_pending <= 0;
            end else if (peek_pending) begin
                if (retire_peek) peek_pending <= 0;
            end else if (can_peek && know_word) begin
                peek_pending <= 1;
                saved_word_valid <= prefix_valid;
                saved_invalid_word <= prefix_invalid;
                saved_end_seen <= end_seen;
                saved_has_sign <= prefix_bits < valid_bits;
                saved_is_exp <= prefix_is_exp;
                saved_empty_padding <= valid_bits <= 7 && lookahead == 0;
                saved_lookahead <= lookahead;
                saved_prefix <= prefix;
                saved_book <= codebook;
                word_bits <= prefix_bits;
            end
        end
    end else begin : direct_word
        prores_word_peek peek (
            .lookahead, .valid_bits, .codebook, .word_valid, .invalid_word,
            .word_bits, .word_code, .small_code
        );
        assign peek_end_seen = end_seen;
        assign peek_empty_padding = valid_bits <= 7 && lookahead == 0;
        assign has_sign = word_bits < valid_bits;
        assign negative_ac = lookahead[5'd31 - 5'(word_bits)];
    end

    function automatic logic [7:0] next_dc_book(input logic [3:0] value);
        case (value)
            0: return 8'h04;
            1, 2: return 8'h28;
            3, 4: return 8'h4d;
            default: return 8'h70;
        endcase
    endfunction

    always_comb begin
        pop_bits = word_bits;
        pop_valid = 0;
        case (state)
            // A bad previous DC retires the plane below. The next reservoir
            // pop is then discarded with the rest of that plane's bits.
            DC: pop_valid = want_dc && word_valid;
            RUN: pop_valid = word_valid && !bad_level;
            LEVEL: begin
                pop_bits = word_bits + 1;
                pop_valid = word_valid && has_sign && coeff_slot_free && !bad_run;
            end
            default: ;
        endcase
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            coeff_pending <= 0;
            dc_pending <= 0;
            end_seen <= 0;
        end else begin
            if (in_valid && in_ready && in_last)
                end_seen <= 1;
            if (coeff_pending && coeff_ready)
                coeff_pending <= 0;
            if (bad_level) begin
                coeff_pending <= 0;
                status <= 3;
                state <= FINISH;
            end else case (state)
                IDLE: if (start_accept) begin
                    end_seen <= 0;
                    dc_pending <= 0;
                    dc_read <= 0;
                    dc_bits <= 0;
                    if (log2_blocks > 5) begin
                        status <= 1;
                        state <= RESULT;
                    end else begin
                        blocks <= 6'd1 << log2_blocks;
                        block_shift <= log2_blocks;
                        block_mask <= 5'((6'd1 << log2_blocks) - 1);
                        position <= 11'((6'd1 << log2_blocks) - 1);
                        position_limit <= 12'd64 << log2_blocks;
                        dc_book <= 8'hb8;
                        run_book <= RUN_BOOKS[4];
                        level_code <= 1;
                        state <= DC;
                    end
                end
                DC: begin
                    if (reduce_dc) begin
                        dc_pending <= 0;
                        if (!bad_dc) begin
                            previous_dc <= 16'(reconstructed);
                            prior_negative <= dc_index != 0 && negative_dc;
                            coeff_pending <= 1;
                            coeff_dc <= 1;
                            coeff_block <= dc_index;
                            coeff_scan_index <= 0;
                            coeff_raster_index <= 0;
                            coeff_run <= 0;
                        end
                    end
                    if (pop_valid && pop_ready && !(reduce_dc && bad_dc)) begin
                        dc_pending <= 1;
                        dc_read <= dc_read + 1;
                        dc_bits <= dc_bits + 10'(word_bits);
                        dc_index <= 5'(dc_read);
                        dc_code <= word_code[16:0];
                        dc_overflow <= |word_code[30:17];
                        dc_book <= dc_read == 0 ? 8'h70 : next_dc_book(small_code);
                    end
                    if (reduce_dc && bad_dc) begin
                        status <= 3;
                        state <= FINISH;
                    end else if (reduce_dc && last_dc) begin
                        state <= RUN;
                    end else if (want_dc && !word_valid && (invalid_word || peek_end_seen)) begin
                        status <= invalid_word ? 3 : 2;
                        state <= FINISH;
                    end
                end
                RUN: begin
                    if (word_valid) begin
                        run_value <= 11'(word_code);
                        run_overflow <= |word_code[30:11];
                        run_book <= RUN_BOOKS[small_code];
                        // Use the RUN cycle to select the next LEVEL book
                        // from the preceding registered LEVEL code.
                        level_book <= LEVEL_BOOKS[level_code >= 8 ? 4'd9 : level_code + 1'b1];
                        state <= LEVEL;
                    end else if (peek_end_seen && peek_empty_padding) begin
                        status <= 0;
                        state <= FINISH;
                    end else if (invalid_word || peek_end_seen) begin
                        status <= invalid_word ? 3 : 2;
                        state <= FINISH;
                    end
                end
                LEVEL: begin
                    if (bad_run) begin
                        status <= 3;
                        state <= FINISH;
                    end else if (word_valid && has_sign) begin
                        if (coeff_slot_free) begin
                            position <= 11'(new_position);
                            coeff_block <= 5'(new_position) & block_mask;
                            coeff_scan_index <= 6'(new_position >> block_shift);
                            coeff_raster_index <= PROGRESSIVE_SCAN[6'(new_position >> block_shift)];
                            coeff_run <= run_value;
                            level_minus_1 <= word_code[14:0];
                            level_overflow <= |word_code[30:15];
                            level_negative <= negative_ac;
                            coeff_pending <= 1;
                            coeff_dc <= 0;
                            level_code <= small_code;
                            state <= RUN;
                        end
                    end else if (invalid_word || peek_end_seen) begin
                        status <= invalid_word ? 3 : 2;
                        state <= FINISH;
                    end
                end
                FINISH: if (coeff_slot_free)
                    state <= RESULT;
                RESULT: if (status_ready)
                    state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
