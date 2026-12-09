`timescale 1ns/1ps

// One compressed ProRes VLC from an MSB-first lookahead. The caller owns
// buffering, consumption, codebook history and the end-of-plane decision.
module prores_word_peek (
    input logic [31:0] lookahead,
    input logic [5:0] valid_bits,
    input logic [7:0] codebook,
    output logic word_valid, invalid_word,
    output logic [5:0] word_bits,
    output logic [30:0] word_code,
    output logic [3:0] small_code
);
    logic [5:0] prefix;
    logic is_exp;
    prores_word_prefix geometry (.*);
    prores_word_value value_stage (.*);
endmodule

module prores_word_prefix (
    input logic [31:0] lookahead,
    input logic [5:0] valid_bits,
    input logic [7:0] codebook,
    output logic word_valid, invalid_word, is_exp,
    output logic [5:0] word_bits, prefix
);
    logic [7:0] nibble_has_one;
    logic [7:0][1:0] nibble_prefix;
    wire [1:0] switch_bits = codebook[1:0];
    wire [2:0] rice_order = codebook[7:5];
    wire [2:0] exp_order = codebook[4:2];
    assign is_exp = prefix > 6'(switch_bits);
    wire [6:0] exp_length_bias = 7'(exp_order) - 7'(switch_bits);
    wire [6:0] exp_length = {prefix, 1'b0} + exp_length_bias;
    wire [6:0] rice_length = 7'(prefix) + 7'(rice_order) + 1;
    wire [6:0] full_length = is_exp ? exp_length : rice_length;
    wire [5:0] length = 6'(full_length);

    // Find the first nonzero nibble and the first one within it in parallel.
    for (genvar group = 0; group < 8; group++) begin : leading_nibble
        wire [3:0] nibble = lookahead[4*group+:4];
        assign nibble_has_one[group] = |nibble;
        assign nibble_prefix[group] = {~(|nibble[3:2]), !(nibble[3] || (!nibble[2] && nibble[1]))};
    end

    always_comb begin
        casez (nibble_has_one)
            8'b1???????: prefix = {4'd0, nibble_prefix[7]};
            8'b01??????: prefix = {4'd1, nibble_prefix[6]};
            8'b001?????: prefix = {4'd2, nibble_prefix[5]};
            8'b0001????: prefix = {4'd3, nibble_prefix[4]};
            8'b00001???: prefix = {4'd4, nibble_prefix[3]};
            8'b000001??: prefix = {4'd5, nibble_prefix[2]};
            8'b0000001?: prefix = {4'd6, nibble_prefix[1]};
            8'b00000001: prefix = {4'd7, nibble_prefix[0]};
            default:     prefix = 6'd32;
        endcase
    end

    always_comb begin
        word_valid = 0;
        invalid_word = 0;
        word_bits = 0;
        if (prefix < valid_bits) begin
            if (full_length > 31)
                invalid_word = 1;
            else if (length <= valid_bits) begin
                word_valid = 1;
                word_bits = length;
            end
        end else if (valid_bits >= 31)
            invalid_word = 1;
    end
endmodule

module prores_word_value (
    input logic [31:0] lookahead,
    input logic [7:0] codebook,
    input logic [5:0] word_bits, prefix,
    input logic word_valid, is_exp,
    output logic [30:0] word_code,
    output logic [3:0] small_code
);
    wire [1:0] switch_bits = codebook[1:0];
    wire [2:0] rice_order = codebook[7:5];
    wire [2:0] exp_order = codebook[4:2];
    wire [31:0] encoded = lookahead >> (6'd32 - word_bits);
    wire [31:0] rice_mask = (32'd1 << rice_order) - 1;
    wire [30:0] exp_code_bias = ((31'(switch_bits) + 1) << rice_order) - (31'd1 << exp_order);

    // Only the bounded prefixes can yield an adaptive table index below 15.
    wire [9:0] bounded_exp = {1'b0, encoded[8:0]} + 10'(exp_code_bias);
    wire [8:0] bounded_rice = (9'(prefix) << rice_order) | 9'(encoded & rice_mask);
    wire exp_wide = 7'(prefix) + 7'(exp_order) > 7'(switch_bits) + 7'd9;
    assign small_code = !word_valid ? 4'd0 : is_exp ?
        ((exp_wide || (|bounded_exp[9:4])) ? 4'd15 : bounded_exp[3:0]) :
        ((|bounded_rice[8:4]) ? 4'd15 : bounded_rice[3:0]);
    assign word_code = !word_valid ? 31'd0 : is_exp ? 31'(encoded) + exp_code_bias :
                       (31'(prefix) << rice_order) | 31'(encoded & rice_mask);
endmodule
