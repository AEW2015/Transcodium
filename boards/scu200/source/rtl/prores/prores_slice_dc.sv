`timescale 1ns/1ps

// Serial correctness baseline for the DC prefix of one ProRes slice plane.
// The source retains the first AC bit after the final DC coefficient.
module prores_slice_dc (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic [5:0] block_count,
    input logic bit_valid, bit_data, bit_last,
    output logic bit_ready,
    output logic coeff_valid,
    input logic coeff_ready,
    output logic [4:0] coeff_index,
    output logic signed [15:0] coeff_value,
    output logic coeff_last,
    output logic status_valid,
    input logic status_ready,
    output logic [1:0] status
);
    typedef enum logic [2:0] {IDLE, PREFIX, SUFFIX, RECONSTRUCT, COEFF, RESULT} state_t;
    state_t state;
    logic [4:0] zeros, suffix_left;
    logic [7:0] codebook;
    logic [30:0] word_base, suffix;
    logic [5:0] blocks;
    logic prior_negative, end_seen;
    logic signed [15:0] previous;
    wire [1:0] switch_bits = codebook[1:0];
    wire [2:0] exp_order = codebook[4:2];
    wire [2:0] rice_order = codebook[7:5];
    wire use_exponential = zeros > 5'(switch_bits);
    wire [5:0] suffix_bits = use_exponential ?
        6'(exp_order) - 6'(switch_bits) + 6'(zeros) - 1 : 6'(rice_order);
    wire [6:0] code_bits = 7'(zeros) + 7'(suffix_bits) + 1;
    wire [30:0] base = use_exponential ?
        (31'd1 << suffix_bits) - (31'd1 << exp_order) +
        ((31'(switch_bits) + 1) << rice_order) :
        31'(zeros) << rice_order;
    wire [30:0] code = word_base + suffix;
    wire [30:0] magnitude = (code + 31'd1) >> 1;
    wire negative = coeff_index == 0 ? code[0] :
                    code != 0 && (prior_negative ^ code[0]);
    wire signed [31:0] delta = negative ? -$signed({1'b0, magnitude}) :
                                                        $signed({1'b0, magnitude});
    wire signed [32:0] reconstructed =
        (coeff_index == 0 ? 33'sd0 : 33'($signed(previous))) + 33'($signed(delta));

    function automatic logic [7:0] adaptive_book(input logic [30:0] value);
        if (value == 0)
            return 8'h04;
        if (value < 3)
            return 8'h28;
        if (value < 5)
            return 8'h4d;
        return 8'h70;
    endfunction

    assign start_ready = state == IDLE;
    assign bit_ready = state == PREFIX || state == SUFFIX;
    assign coeff_valid = state == COEFF;
    assign coeff_last = 6'(coeff_index) + 6'd1 == blocks;
    assign status_valid = state == RESULT;

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
        end else begin
            case (state)
                IDLE: if (start_valid) begin
                    if (block_count == 0 || block_count > 32) begin
                        status <= 1;
                        state <= RESULT;
                    end else begin
                        blocks <= block_count;
                        codebook <= 8'hb8;
                        coeff_index <= 0;
                        zeros <= 0;
                        state <= PREFIX;
                    end
                end
                PREFIX: if (bit_valid) begin
                    if (!bit_data) begin
                        if (bit_last || zeros == 30) begin
                            status <= bit_last ? 2 : 3;
                            state <= RESULT;
                        end else
                            zeros <= zeros + 1;
                    end else if (code_bits > 31) begin
                        status <= 3;
                        state <= RESULT;
                    end else if (bit_last && suffix_bits != 0) begin
                        status <= 2;
                        state <= RESULT;
                    end else begin
                        word_base <= base;
                        suffix <= 0;
                        suffix_left <= 5'(suffix_bits);
                        end_seen <= bit_last;
                        state <= suffix_bits == 0 ? RECONSTRUCT : SUFFIX;
                    end
                end
                SUFFIX: if (bit_valid) begin
                    suffix <= {suffix[29:0], bit_data};
                    suffix_left <= suffix_left - 1;
                    end_seen <= bit_last;
                    if (suffix_left == 1)
                        state <= RECONSTRUCT;
                    else if (bit_last) begin
                        status <= 2;
                        state <= RESULT;
                    end
                end
                RECONSTRUCT: begin
                    if (reconstructed < -33'sd32768 || reconstructed > 33'sd32767) begin
                        status <= 3;
                        state <= RESULT;
                    end else begin
                        coeff_value <= 16'(reconstructed);
                        previous <= 16'(reconstructed);
                        prior_negative <= coeff_index == 0 ? 1'b0 : negative;
                        codebook <= coeff_index == 0 ? 8'h70 : adaptive_book(code);
                        state <= COEFF;
                    end
                end
                COEFF: if (coeff_ready) begin
                    if (coeff_last || end_seen) begin
                        status <= coeff_last ? 0 : 2;
                        state <= RESULT;
                    end else begin
                        zeros <= 0;
                        coeff_index <= coeff_index + 1;
                        state <= PREFIX;
                    end
                end
                RESULT: if (status_ready)
                    state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
