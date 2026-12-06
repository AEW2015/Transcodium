`timescale 1ns/1ps

// 64-bit MSB-first reservoir. A source beat holds its first byte in [31:24].
// Pop and refill may succeed on the same cycle.
module prores_bit_reservoir (
    input logic clk, reset,
    input logic push_valid,
    input logic [2:0] push_bytes,
    input logic [31:0] push_data,
    output logic push_ready,
    input logic pop_valid,
    input logic [5:0] pop_bits,
    output logic pop_ready,
    output logic [31:0] lookahead,
    output logic [5:0] valid_bits
);
    logic [63:0] buffer;
    logic [6:0] count;
    wire [6:0] push_bits = {1'b0, push_bytes, 3'b000};
    wire [6:0] pop_count = pop_valid && pop_ready ? 7'(pop_bits) : 7'd0;
    wire [6:0] remaining = count - pop_count;
    wire [63:0] shifted = buffer << pop_count;
    wire [31:0] input_mask = 32'hffff_ffff << (7'd32 - push_bits);
    wire [63:0] append = {push_data & input_mask, 32'b0} >> remaining;

    assign pop_ready = pop_bits != 0 && pop_bits <= valid_bits;
    assign push_ready = push_bytes >= 1 && push_bytes <= 4 && remaining + push_bits <= 64;
    assign lookahead = buffer[63:32];
    assign valid_bits = count > 32 ? 6'd32 : 6'(count);

    always_ff @(posedge clk) begin
        if (reset) begin
            buffer <= 0;
            count <= 0;
        end else if (push_valid && push_ready) begin
            buffer <= shifted | append;
            count <= remaining + push_bits;
        end else if (pop_valid && pop_ready) begin
            buffer <= shifted;
            count <= remaining;
        end
    end
endmodule
