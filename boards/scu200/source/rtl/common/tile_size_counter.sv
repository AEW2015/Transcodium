`timescale 1ns/1ps

// Count AV1 tile bytes from Q15 symbol bounds. Byte carry changes values,
// while renormalization shifts and the termination bit determine length.
module tile_size_counter #(
    parameter int AW = 15
) (
    input logic clk, reset, start, submit, finish,
    input logic [15:0] fl, fh,
    input logic [3:0] symbol, max_symbol,
    output logic ready, done, error,
    output logic [AW:0] size
);
    typedef enum logic [1:0] {IDLE, UPDATE, NORMALIZE} state_t;
    state_t state;
    logic [15:0] span, raw_range;
    logic [17:0] prod_l, prod_h;
    logic [6:0] corr_l, corr_h;
    logic first;
    logic [AW+2:0] bits;

    wire [16:0] upper = prod_l[17:1] + {10'd0,corr_l};
    wire [16:0] lower = prod_h[17:1] + {10'd0,corr_h};
    wire [3:0] shift = leading_zeroes(raw_range);
    wire [AW+3:0] next_bits = {1'b0,bits} + {{AW{1'b0}},shift};

    function automatic logic [3:0] leading_zeroes(input logic [15:0] value);
        leading_zeroes = 15;
        for (int i = 1; i < 16; i++)
            if (value[i]) leading_zeroes = 4'(15-i);
    endfunction

    assign ready = state == IDLE && !done && !error;

    always_ff @(posedge clk) begin
        if (reset || start) begin
            state <= IDLE;
            span <= 16'h8000;
            bits <= 0;
            size <= 0;
            done <= 0;
            error <= 0;
        end else case (state)
            IDLE: if (submit && ready) begin
                if (fl > 16'h8000 || fh > fl || symbol > max_symbol) error <= 1;
                else begin
                    prod_l <= span[15:8] * fl[15:6];
                    prod_h <= span[15:8] * fh[15:6];
                    corr_l <= ({3'd0,max_symbol} - {3'd0,symbol} + 7'd1) << 2;
                    corr_h <= ({3'd0,max_symbol} - {3'd0,symbol}) << 2;
                    first <= fl == 16'h8000;
                    state <= UPDATE;
                end
            end else if (finish && ready) begin
                size <= {1'b0,bits[AW+2:3]} + 1'b1;
                done <= 1;
            end
            UPDATE: begin
                raw_range <= first ? 16'({1'b0,span} - lower) : 16'(upper - lower);
                state <= NORMALIZE;
            end
            NORMALIZE: begin
                span <= raw_range << shift;
                bits <= next_bits[AW+2:0];
                if (next_bits[AW+3]) error <= 1;
                state <= IDLE;
            end
            default: state <= IDLE;
        endcase
    end
endmodule
