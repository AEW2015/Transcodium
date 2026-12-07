`timescale 1ns/1ps

// 64-bit MSB-first reservoir. A source beat holds its first byte in [31:24].
// Pop and refill may succeed on the same cycle.
module prores_bit_reservoir #(
    parameter bit CHECK_POP_READY = 1
) (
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
    wire valid_pop = pop_bits != 0 && pop_bits <= valid_bits;
    wire pop = pop_valid && pop_ready;
    wire [6:0] remaining = pop ? count - 7'(pop_bits) : count;
    wire [63:0] shifted = buffer << pop_bits;
    wire [63:0] retained = pop ? shifted : buffer;
    wire [31:0] input_mask = 32'hffff_ffff << (7'd32 - push_bits);
    wire [63:0] append = {push_data & input_mask, 32'b0} >> remaining;

    assign pop_ready = !CHECK_POP_READY || valid_pop;
    assign push_ready = push_bytes >= 1 && push_bytes <= 4 && remaining + push_bits <= 64;
    assign lookahead = buffer[63:32];
    assign valid_bits = count > 32 ? 6'd32 : 6'(count);

`ifndef SYNTHESIS
    always @(posedge clk)
        if (!reset && !CHECK_POP_READY && pop_valid)
            assert (valid_pop) else $error("Unvalidated ProRes reservoir pop");
`endif

    always_ff @(posedge clk) begin
        if (reset) begin
            buffer <= 0;
            count <= 0;
        end else if (push_valid && push_ready) begin
            buffer <= retained | append;
            count <= remaining + push_bits;
        end else if (pop) begin
            buffer <= shifted;
            count <= remaining;
        end
    end
endmodule
