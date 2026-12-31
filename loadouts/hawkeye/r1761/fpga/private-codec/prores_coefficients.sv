// Progressive ProRes component VLC decoder, SMPTE RDD 36 section 7.1.
// Input words are MSB-first, with 1..4 valid bytes at the high end of each word.
// The producer marks the final word for one component. Coefficients are sparse
// scan indices: all DCs are emitted, followed by only nonzero ACs.
// Terminal status validates the component. A producer drops pending input on
// error or synchronous reset. A downstream consumer discards provisional data.
module p4v2_prores_coefficients (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [2:0] log2_blocks,

    input  logic in_valid,
    output logic in_ready,
    input  logic [31:0] in_word,
    input  logic [2:0] in_bytes,
    input  logic in_last,

    output logic coeff_valid,
    input  logic coeff_ready,
    output logic [10:0] coeff_index,
    output logic signed [15:0] coeff_value,
    output logic done_valid,
    input  logic done_ready,
    output logic [2:0] done_status
);
    localparam logic [2:0] OK = 0, BAD_START = 1, BAD_WORD = 2, BAD_CODE = 3, BAD_RANGE = 4;
    typedef enum logic [2:0] {IDLE, FIRST_DC, DC, RUN, LEVEL, STOP} phase_t;
    typedef struct packed {
        logic [1:0] rice_last;
        logic [2:0] rice_order, exp_order;
        logic [5:0] suffix_bias, exp_length_bias, rice_length_bias;
    } codebook_t;

    function automatic codebook_t book(input logic [1:0] rice_last,
                                       input logic [2:0] rice_order, exp_order,
                                       input logic has_sign);
        logic [5:0] bias;
        bias = {3'd0, exp_order} - {4'd0, rice_last};
        return {rice_last, rice_order, exp_order, bias - 6'd1, bias + {5'd0, has_sign},
                {3'd0, rice_order} + 6'd1 + {5'd0, has_sign}};
    endfunction

    localparam codebook_t EXP0 = book(0, 0, 1, 0), EXP1 = book(0, 1, 2, 0),
        EXP2 = book(0, 2, 3, 0), EXP3 = book(0, 3, 4, 0), EXP5 = book(0, 5, 6, 0),
        DC2 = book(1, 2, 3, 0);

    phase_t phase, token_phase;
    codebook_t run_table, level_table, active_codebook;
    logic [63:0] reservoir;
    logic [6:0] available;
    logic eof, stopped, emitted;
    logic [5:0] dc_remaining;
    logic [11:0] scan_index, slots;
    logic signed [15:0] previous_dc;
    logic previous_delta_negative;

    logic [1:0] rice_last;
    logic [2:0] rice_order, exp_order;
    logic [4:0] prefix;
    logic [5:0] suffix_bits, used_bits, consumed;
    logic [17:0] decoded_symbol;
    logic [63:0] suffix_value, aligned_token, discard, next_reservoir;
    logic [31:0] input_data;
    logic accept, invalid_word, active, finish_pad, invalid_code, enough_bits;

    logic token_valid, token_advance, token_push, token_pop;
    logic token_stop, token_ac_negative, token_wide, token_bad_code;
    logic token_run_level_pair, pair_ready, pair_level_negative;
    logic pair_run_valid, pair_level_valid;
    logic [3:0] token_pair_run_symbol, pair_run_symbol;
    logic [5:0] pair_bits;
    logic [17:0] pair_level_symbol;
    logic [17:0] token_symbol;
    logic signed [17:0] signed_code, corrected_delta, new_dc;
    logic [17:0] run_position;

    assign start_ready = !rst && phase == IDLE;
    assign coeff_valid = !rst && emitted;
    assign done_valid = !rst && stopped && !emitted;
    assign active = phase != IDLE && phase != STOP;
    assign in_ready = !rst && active && !eof && available <= 7'd32;
    assign accept = in_valid && in_ready;
    assign invalid_word = accept && (in_bytes == 0 || in_bytes > 3'd4);
    assign finish_pad = eof && phase == RUN && available <= 7'd31 && reservoir == 64'd0;
    assign invalid_code = (available >= (phase == RUN ? 7'd32 : 7'd17) && prefix == 5'd17)
                        || (eof && (prefix == 5'd17 || {1'b0, used_bits} > available));
    assign enough_bits = prefix != 5'd17 && {1'b0, used_bits} <= available;

    // Token extraction and coefficient retirement use separate registers.
    // A RUN updates only the run table and a LEVEL updates only the level
    // table. DC adaptation uses the coded symbol, independent of signed
    // reconstruction, so consecutive tokens still enter at one per clock.
    assign token_pop = token_valid && (!emitted || coeff_ready);
    assign token_advance = !token_valid || token_pop;
    assign token_push = active && token_advance && (finish_pad || invalid_code || enough_bits);
    assign consumed = token_push && !finish_pad && !invalid_code ?
                      (pair_ready ? pair_bits : used_bits) : 6'd0;

    // Decode any complete RUN through five bits, then a complete LEVEL
    // through five bits and its sign. The final result crosses the original
    // token register. Longer or partial pairs take the ordinary slow path.
    // Return the unsigned code length, value and following bit (LEVEL sign).
    function automatic logic [7:0] short47(input codebook_t code, input logic [5:0] bits);
        unique casez ({code.rice_last, code.rice_order[1:0], code.exp_order[1:0], bits[5:1]})
            11'b00_00_01_1????: short47 = {3'd1, 4'd0, bits[4]};
            11'b00_00_01_010??: short47 = {3'd3, 4'd1, bits[2]};
            11'b00_00_01_011??: short47 = {3'd3, 4'd2, bits[2]};
            11'b00_00_01_00100: short47 = {3'd5, 4'd3, bits[0]};
            11'b00_00_01_00101: short47 = {3'd5, 4'd4, bits[0]};
            11'b00_00_01_00110: short47 = {3'd5, 4'd5, bits[0]};
            11'b00_00_01_00111: short47 = {3'd5, 4'd6, bits[0]};
            11'b00_01_10_10???: short47 = {3'd2, 4'd0, bits[3]};
            11'b00_01_10_11???: short47 = {3'd2, 4'd1, bits[3]};
            11'b00_01_10_0100?: short47 = {3'd4, 4'd2, bits[1]};
            11'b00_01_10_0101?: short47 = {3'd4, 4'd3, bits[1]};
            11'b00_01_10_0110?: short47 = {3'd4, 4'd4, bits[1]};
            11'b00_01_10_0111?: short47 = {3'd4, 4'd5, bits[1]};
            11'b00_10_11_100??: short47 = {3'd3, 4'd0, bits[2]};
            11'b00_10_11_101??: short47 = {3'd3, 4'd1, bits[2]};
            11'b00_10_11_110??: short47 = {3'd3, 4'd2, bits[2]};
            11'b00_10_11_111??: short47 = {3'd3, 4'd3, bits[2]};
            11'b00_10_11_01000: short47 = {3'd5, 4'd4, bits[0]};
            11'b00_10_11_01001: short47 = {3'd5, 4'd5, bits[0]};
            11'b00_10_11_01010: short47 = {3'd5, 4'd6, bits[0]};
            11'b00_10_11_01011: short47 = {3'd5, 4'd7, bits[0]};
            11'b00_10_11_01100: short47 = {3'd5, 4'd8, bits[0]};
            11'b00_10_11_01101: short47 = {3'd5, 4'd9, bits[0]};
            11'b00_10_11_01110: short47 = {3'd5, 4'd10, bits[0]};
            11'b00_10_11_01111: short47 = {3'd5, 4'd11, bits[0]};
            11'b01_00_01_1????: short47 = {3'd1, 4'd0, bits[4]};
            11'b01_00_01_01???: short47 = {3'd2, 4'd1, bits[3]};
            11'b01_00_01_0010?: short47 = {3'd4, 4'd2, bits[1]};
            11'b01_00_01_0011?: short47 = {3'd4, 4'd3, bits[1]};
            11'b01_01_10_10???: short47 = {3'd2, 4'd0, bits[3]};
            11'b01_01_10_11???: short47 = {3'd2, 4'd1, bits[3]};
            11'b01_01_10_010??: short47 = {3'd3, 4'd2, bits[2]};
            11'b01_01_10_011??: short47 = {3'd3, 4'd3, bits[2]};
            11'b01_01_10_00100: short47 = {3'd5, 4'd4, bits[0]};
            11'b01_01_10_00101: short47 = {3'd5, 4'd5, bits[0]};
            11'b01_01_10_00110: short47 = {3'd5, 4'd6, bits[0]};
            11'b01_01_10_00111: short47 = {3'd5, 4'd7, bits[0]};
            11'b10_00_01_1????: short47 = {3'd1, 4'd0, bits[4]};
            11'b10_00_01_01???: short47 = {3'd2, 4'd1, bits[3]};
            11'b10_00_01_001??: short47 = {3'd3, 4'd2, bits[2]};
            11'b10_00_01_00010: short47 = {3'd5, 4'd3, bits[0]};
            11'b10_00_01_00011: short47 = {3'd5, 4'd4, bits[0]};
            11'b10_00_10_1????: short47 = {3'd1, 4'd0, bits[4]};
            11'b10_00_10_01???: short47 = {3'd2, 4'd1, bits[3]};
            11'b10_00_10_001??: short47 = {3'd3, 4'd2, bits[2]};
            default: short47 = 8'd0;
        endcase
    endfunction

    // Decode the six LEVEL books once, ahead of all five bit alignments.
    // Keep the original truncated key and the RUN-only 1/1/2 case so even
    // a noncanonical table has the same short result as short47.
    typedef struct packed {
        logic exp0, exp1, exp2, rice1, rice2, rice2_exp2, run_only;
    } level_modes_t;

    function automatic level_modes_t level_modes90(input codebook_t code);
        logic [5:0] key;
        key = {code.rice_last, code.rice_order[1:0], code.exp_order[1:0]};
        return {key == 6'b00_00_01, key == 6'b00_01_10, key == 6'b00_10_11,
                key == 6'b01_00_01, key == 6'b10_00_01, key == 6'b10_00_10,
                key == 6'b01_01_10};
    endfunction

    // Bits after the leading one are the variable suffix and the sign.
    // A zero result requests the unmodified scalar path for longer codes.
    function automatic logic [7:0] short_level90(input level_modes_t mode, input logic [5:0] bits);
        short_level90 = 8'd0;
        unique casez (bits[5:2])
            4'b1???: unique case (1'b1)
                mode.exp0 || mode.rice1 || mode.rice2 || mode.rice2_exp2: short_level90 = {3'd1, 4'd0, bits[4]};
                mode.exp1 || mode.run_only: short_level90 = {3'd2, 3'd0, bits[4], bits[3]};
                mode.exp2: short_level90 = {3'd3, 2'd0, bits[4:3], bits[2]};
                default: short_level90 = 8'd0;
            endcase
            4'b01??: unique case (1'b1)
                mode.rice1 || mode.rice2 || mode.rice2_exp2: short_level90 = {3'd2, 4'd1, bits[3]};
                mode.exp0: short_level90 = {3'd3, 2'd0, bits[3], !bits[3], bits[2]};
                mode.run_only: short_level90 = {3'd3, 3'd1, bits[3], bits[2]};
                mode.exp1: short_level90 = {3'd4, 1'b0, bits[3], !bits[3], bits[2], bits[1]};
                mode.exp2: short_level90 = {3'd5, bits[3], !bits[3], bits[2:1], bits[0]};
                default: short_level90 = 8'd0;
            endcase
            4'b001?: unique case (1'b1)
                mode.rice2 || mode.rice2_exp2: short_level90 = {3'd3, 4'd2, bits[2]};
                mode.rice1: short_level90 = {3'd4, 3'd1, bits[2], bits[1]};
                mode.exp0: short_level90 = {3'd5, 4'd3 + {2'd0,bits[2:1]}, bits[0]};
                mode.run_only: short_level90 = {3'd5, 2'd1, bits[2:1], bits[0]};
                default: short_level90 = 8'd0;
            endcase
            4'b0001: if (mode.rice2)
                short_level90 = {3'd5, 1'b0, bits[1], {2{!bits[1]}}, bits[0]};
            default: short_level90 = 8'd0;
        endcase
    endfunction

    level_modes_t level_modes;
    assign level_modes = level_modes90(level_table);
    logic [7:0] short_run, short_level;
    logic [7:0] shifted_level [1:5];
    for (genvar shift = 1; shift <= 5; shift++) begin : level_lookahead
        assign shifted_level[shift] = short_level90(level_modes, reservoir[63-shift -: 6]);
    end
    assign short_run = short47(active_codebook, reservoir[63:58]);
    always_comb begin
        case (short_run[7:5])
            3'd1: short_level = shifted_level[1];
            3'd2: short_level = shifted_level[2];
            3'd3: short_level = shifted_level[3];
            3'd4: short_level = shifted_level[4];
            3'd5: short_level = shifted_level[5];
            default: short_level = 8'd0;
        endcase
    end
    assign pair_run_valid = |short_run[7:5];
    assign pair_level_valid = |short_level[7:5];
    assign pair_bits = {3'd0, short_run[7:5]} + {3'd0, short_level[7:5]} + 6'd1;
    assign pair_run_symbol = short_run[4:1];
    assign pair_level_symbol = {14'd0, short_level[4:1]};
    assign pair_level_negative = short_level[0];
    assign pair_ready = phase == RUN && pair_run_valid && pair_level_valid &&
                        available >= {1'b0, pair_bits};

    assign signed_code = token_symbol[0] ? -$signed({1'b0, token_symbol[17:1]}) - 18'sd1
                                         : $signed({1'b0, token_symbol[17:1]});
    assign corrected_delta = previous_delta_negative ? -signed_code : signed_code;
    assign new_dc = {{2{previous_dc[15]}}, previous_dc} + corrected_delta;
    assign run_position = {6'd0, scan_index} +
                          (token_run_level_pair ? {14'd0, token_pair_run_symbol} : token_symbol);

    assign rice_last = active_codebook.rice_last;
    assign rice_order = active_codebook.rice_order;
    assign exp_order = active_codebook.exp_order;

    function automatic codebook_t next_dc_table(input logic [2:0] order,
                                                 input logic [4:0] head);
        // DC adaptation only distinguishes coded symbols 0, 1/2 and 3/4
        // from larger ones. For the four reachable DC books every one of
        // those small symbols has a codeword at most five bits long. Match
        // those bits directly so the next book need not wait for the suffix
        // shifter or the reconstructed symbol. The first DC still uses EXP5.
        casez ({order, head})
            8'b000_1????, 8'b001_10???, 8'b010_100??, 8'b011_1000?: next_dc_table = EXP0;
            8'b000_01???, 8'b001_11???, 8'b001_0100?, 8'b010_101??,
            8'b010_110??, 8'b011_1001?, 8'b011_1010?: next_dc_table = EXP1;
            8'b000_0010?, 8'b001_0101?, 8'b001_0110?, 8'b010_111??,
            8'b010_0100?, 8'b011_1011?, 8'b011_1100?: next_dc_table = DC2;
            default: next_dc_table = EXP3;
        endcase
    endfunction

    function automatic codebook_t next_run_table(input logic [17:0] value);
        if (value <= 18'd1) next_run_table = book(2, 0, 1, 0);
        else if (value <= 18'd3) next_run_table = book(1, 0, 1, 0);
        else if (value == 18'd4) next_run_table = EXP0;
        else if (value <= 18'd8) next_run_table = book(1, 1, 2, 0);
        else if (value <= 18'd14) next_run_table = EXP1;
        else next_run_table = EXP2;
    endfunction

    function automatic codebook_t next_run_prefix_table(input logic [1:0] book_last, book_order,
                                                       input logic [63:29] head);
        // All RUN symbols that change the next book need at most nine bits.
        unique casez ({book_last, book_order, head[63:55]})
            13'b10_00_01???????, 13'b10_00_1????????, 13'b01_00_01???????,
            13'b01_00_1????????, 13'b00_00_010??????, 13'b00_00_1????????,
            13'b01_01_1????????, 13'b00_01_1????????, 13'b00_10_10???????: next_run_prefix_table = book(2, 0, 1, 0);
            13'b10_00_00010????, 13'b10_00_001??????, 13'b01_00_001??????,
            13'b00_00_00100????, 13'b00_00_011??????, 13'b01_01_01???????,
            13'b00_01_010??????, 13'b00_10_11???????: next_run_prefix_table = book(1, 0, 1, 0);
            13'b10_00_00011????, 13'b01_00_000100???, 13'b00_00_00101????,
            13'b01_01_00100????, 13'b00_01_0110?????, 13'b00_10_01000????: next_run_prefix_table = EXP0;
            13'b10_00_00001????, 13'b01_00_00001000?, 13'b01_00_000101???,
            13'b01_00_00011????, 13'b00_00_000100???, 13'b00_00_0011?????,
            13'b01_01_0001000??, 13'b01_01_00101????, 13'b01_01_0011?????,
            13'b00_01_00100????, 13'b00_01_001010???, 13'b00_01_0111?????,
            13'b00_10_01001????, 13'b00_10_0101?????, 13'b00_10_01100????: next_run_prefix_table = book(1, 1, 2, 0);
            13'b10_00_0000010??, 13'b10_00_00000110?, 13'b01_00_00001001?,
            13'b01_00_0000101??, 13'b01_00_0000110??, 13'b01_00_00001110?,
            13'b00_00_000101???, 13'b00_00_00011????, 13'b01_01_0001001??,
            13'b01_01_000101???, 13'b01_01_000110???, 13'b01_01_0001110??,
            13'b00_01_00010000?, 13'b00_01_001011???, 13'b00_01_0011?????,
            13'b00_10_001000???, 13'b00_10_0010010??, 13'b00_10_01101????,
            13'b00_10_0111?????: next_run_prefix_table = EXP1;
            default: begin
                // Preserve the original wrapped symbol for an over-wide EXP2 token.
                // The later token retirement still rejects its wide suffix.
                if (book_last == 0 && book_order == 2 && head[63:47] == 17'd1 && head[46:34] == 0)
                    next_run_prefix_table = next_run_table({13'd0, head[33:29]} - 18'd4);
                else next_run_prefix_table = EXP2;
            end
        endcase
    endfunction

    function automatic codebook_t next_level_table(input logic [17:0] value);
        case (value)
            18'd0: next_level_table = book(2, 0, 2, 1);
            18'd1: next_level_table = book(1, 0, 1, 1);
            18'd2: next_level_table = book(2, 0, 1, 1);
            18'd3: next_level_table = book(0, 0, 1, 1);
            default: next_level_table = value <= 18'd7 ? book(0, 1, 2, 1) : book(0, 2, 3, 1);
        endcase
    endfunction

    function automatic codebook_t next_level_prefix_table(input logic [1:0] book_last,
                                                         input logic [1:0] book_order, book_exp,
                                                         input logic [7:0] head);
        // The six LEVEL books can code the eight adapting values in at
        // most eight bits before the sign. Large codes select the last book.
        // Over-wide tokens are rejected by the existing retirement check.
        unique casez ({book_last, book_order, book_exp, head})
            14'b10_00_10_1???????, 14'b01_00_01_1???????, 14'b10_00_01_1???????,
            14'b00_00_01_1???????, 14'b00_01_10_10??????, 14'b00_10_11_100?????: next_level_prefix_table = book(2, 0, 2, 1);
            14'b10_00_10_01??????, 14'b01_00_01_01??????, 14'b10_00_01_01??????,
            14'b00_00_01_010?????, 14'b00_01_10_11??????, 14'b00_10_11_101?????: next_level_prefix_table = book(1, 0, 1, 1);
            14'b10_00_10_001?????, 14'b01_00_01_0010????, 14'b10_00_01_001?????,
            14'b00_00_01_011?????, 14'b00_01_10_0100????, 14'b00_10_11_110?????: next_level_prefix_table = book(2, 0, 1, 1);
            14'b10_00_10_000100??, 14'b01_00_01_0011????, 14'b10_00_01_00010???,
            14'b00_00_01_00100???, 14'b00_01_10_0101????, 14'b00_10_11_111?????: next_level_prefix_table = book(0, 0, 1, 1);
            14'b10_00_10_000101??, 14'b10_00_10_000110??, 14'b10_00_10_000111??,
            14'b10_00_10_00001000, 14'b01_00_01_000100??, 14'b01_00_01_000101??,
            14'b01_00_01_000110??, 14'b01_00_01_000111??, 14'b10_00_01_00011???,
            14'b10_00_01_0000100?, 14'b10_00_01_0000101?, 14'b10_00_01_0000110?,
            14'b00_00_01_00101???, 14'b00_00_01_00110???, 14'b00_00_01_00111???,
            14'b00_00_01_0001000?, 14'b00_01_10_0110????, 14'b00_01_10_0111????,
            14'b00_01_10_001000??, 14'b00_01_10_001001??, 14'b00_10_11_01000???,
            14'b00_10_11_01001???, 14'b00_10_11_01010???, 14'b00_10_11_01011???: next_level_prefix_table = book(0, 1, 2, 1);
            default: next_level_prefix_table = book(0, 2, 3, 1);
        endcase
    endfunction

    always_comb begin
        prefix = 5'd17;
        for (int n = 16; n >= 0; n--) begin
            if (reservoir[63 - n]) prefix = 5'(n);
        end
        // Precompute each table's constant terms. The total length and suffix
        // are independent additions so discard does not wait for suffix_bits.
        if (prefix <= {3'd0, rice_last}) begin
            suffix_bits = {3'd0, rice_order};
            used_bits = {1'b0, prefix} + active_codebook.rice_length_bias;
        end else begin
            suffix_bits = {1'b0, prefix} + active_codebook.suffix_bias;
            used_bits = {prefix, 1'b0} + active_codebook.exp_length_bias;
        end
        aligned_token = reservoir >> (7'd64 - {1'b0, used_bits});
        suffix_value = (phase == LEVEL ? aligned_token >> 1 : aligned_token) &
                       ((64'd1 << suffix_bits) - 64'd1);
        if (prefix <= {3'd0, rice_last})
            decoded_symbol = ({13'd0, prefix} << rice_order) + suffix_value[17:0];
        else decoded_symbol = (18'd1 << suffix_bits) + suffix_value[17:0] - (18'd1 << exp_order)
                              + (({16'd0, rice_last} + 18'd1) << rice_order);
    end

    always_comb begin
        case (in_bytes)
            3'd1: input_data = {in_word[31:24], 24'd0};
            3'd2: input_data = {in_word[31:16], 16'd0};
            3'd3: input_data = {in_word[31:8], 8'd0};
            default: input_data = in_word;
        endcase
        discard = reservoir << consumed;
        next_reservoir = discard;
        if (accept && !invalid_word)
            next_reservoir = discard | ({input_data, 32'd0} >> (available - {1'b0, consumed}));
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= IDLE;
            emitted <= 1'b0;
            stopped <= 1'b0;
            token_valid <= 1'b0;
        end else begin
            if (coeff_valid && coeff_ready) emitted <= 1'b0;
            if (done_valid && done_ready) begin
                phase <= IDLE;
                stopped <= 1'b0;
            end else if (start_valid && start_ready) begin
                available <= 7'd0;
                reservoir <= 64'd0;
                eof <= 1'b0;
                dc_remaining <= (6'd1 << log2_blocks) - 6'd1;
                slots <= 12'd64 << log2_blocks;
                scan_index <= 12'd0;
                previous_delta_negative <= 1'b0;
                active_codebook <= EXP5;
                run_table <= EXP0;
                level_table <= book(1, 0, 1, 1);
                if (log2_blocks < 3'd1 || log2_blocks > 3'd5) begin
                    done_status <= BAD_START;
                    stopped <= 1'b1;
                    phase <= STOP;
                end else begin
                    done_status <= OK;
                    phase <= FIRST_DC;
                end
            end else if (invalid_word) begin
                done_status <= BAD_WORD;
                stopped <= 1'b1;
                token_valid <= 1'b0;
                phase <= STOP;
            end else begin
                if (accept || token_push) begin
                    reservoir <= next_reservoir;
                    available <= available - {1'b0, consumed} + (accept ? {1'b0, in_bytes, 3'd0} : 7'd0);
                end
                if (accept && in_last) eof <= 1'b1;
                if (token_advance) token_valid <= token_push;
                if (token_push) begin
                    token_phase <= pair_ready ? LEVEL : phase;
                    token_symbol <= pair_ready ? pair_level_symbol : decoded_symbol;
                    token_ac_negative <= pair_ready ? pair_level_negative : aligned_token[0];
                    token_run_level_pair <= pair_ready;
                    token_pair_run_symbol <= pair_run_symbol;
                    token_wide <= suffix_bits > 6'd17;
                    token_stop <= finish_pad;
                    token_bad_code <= !finish_pad && invalid_code;
                    if (finish_pad || invalid_code) phase <= STOP;
                    else if (pair_ready) begin
                        run_table <= next_run_prefix_table(rice_last, rice_order[1:0], reservoir[63:29]);
                        level_table <= next_level_table(pair_level_symbol);
                        active_codebook <= next_run_prefix_table(rice_last, rice_order[1:0], reservoir[63:29]);
                        phase <= RUN;
                    end
                    else case (phase)
                        FIRST_DC: begin
                            active_codebook <= EXP3;
                            phase <= DC;
                        end
                        DC: begin
                            dc_remaining <= dc_remaining - 1'b1;
                            if (dc_remaining == 6'd1) begin
                                active_codebook <= run_table;
                                phase <= RUN;
                            end else active_codebook <= next_dc_table(rice_order, reservoir[63:59]);
                        end
                        RUN: begin
                            run_table <= next_run_prefix_table(rice_last, rice_order[1:0], reservoir[63:29]);
                            active_codebook <= level_table;
                            phase <= LEVEL;
                        end
                        LEVEL: begin
                            level_table <= next_level_prefix_table(rice_last, rice_order[1:0],
                                                                   exp_order[1:0], reservoir[63:56]);
                            active_codebook <= run_table;
                            phase <= RUN;
                        end
                        default: phase <= STOP;
                    endcase
                end

                if (token_pop) begin
                    if (token_stop) stopped <= 1'b1;
                    else if (token_bad_code || token_wide || token_symbol > 18'd131070
                             || (token_phase == FIRST_DC && (signed_code > 18'sd32767 || signed_code < -18'sd32768))
                             || (token_phase == DC && (new_dc > 18'sd32767 || new_dc < -18'sd32768))
                             || (token_phase == RUN && run_position >= {6'd0, slots})
                             || (token_run_level_pair && run_position >= {6'd0, slots})
                             || (token_phase == LEVEL && token_symbol > 18'd32766)) begin
                        done_status <= token_bad_code ? BAD_CODE : BAD_RANGE;
                        stopped <= 1'b1;
                        token_valid <= 1'b0;
                        phase <= STOP;
                    end else case (token_phase)
                        FIRST_DC: begin
                            previous_dc <= signed_code[15:0];
                            coeff_value <= signed_code[15:0];
                            coeff_index <= 0;
                            emitted <= 1'b1;
                            scan_index <= 12'd1;
                        end
                        DC: begin
                            previous_delta_negative <= corrected_delta[17];
                            previous_dc <= new_dc[15:0];
                            coeff_value <= new_dc[15:0];
                            coeff_index <= scan_index[10:0];
                            emitted <= 1'b1;
                            scan_index <= scan_index + 12'd1;
                        end
                        RUN: scan_index <= run_position[11:0];
                        LEVEL: begin
                            coeff_value <= token_ac_negative ? -(token_symbol[15:0] + 16'd1)
                                                             : (token_symbol[15:0] + 16'd1);
                            coeff_index <= token_run_level_pair ? run_position[10:0] : scan_index[10:0];
                            emitted <= 1'b1;
                            scan_index <= token_run_level_pair ? run_position[11:0] + 12'd1 : scan_index + 12'd1;
                        end
                        default: ;
                    endcase
                end
            end
        end
    end
endmodule
