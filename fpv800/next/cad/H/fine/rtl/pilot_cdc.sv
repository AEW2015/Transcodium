`timescale 1ns/1ps
// Pack native bytes before the asynchronous 32-word fabric FIFO.
module pilot_cdc (
    input logic reset_n, source_clk, sink_clk, session,
    output logic spill_error,
    input logic in_valid, in_last, input_certified,
    input logic [7:0] in_byte, in_q,
    output logic in_ready,
    output logic out_valid,
    output logic [72:0] out_data,
    input logic out_ready
);
    logic [63:0] partial;
    logic [2:0] offset;
    logic [63:0] next_word;
    logic fifo_ready;
    logic [1:0] source_release;
    wire flush = (&offset) || in_last;
    assign in_ready = source_release[1] && (!in_last || input_certified) &&
                      (!flush || fifo_ready);
    always_comb begin
        next_word = partial;
        next_word[offset*8 +: 8] = in_byte;
    end
    always_ff @(posedge source_clk or negedge reset_n)
        if (!reset_n) source_release <= 0;
        else source_release <= {source_release[0],1'b1};
    always_ff @(posedge source_clk) begin
        if (!source_release[1]) begin
            offset <= 0;
            partial <= 0;
        end else if (in_valid && in_ready) begin
            offset <= flush ? 3'd0 : offset + 1'b1;
            partial <= flush ? 64'd0 : next_word;
        end
    end
    wire push, packed_ready;
    wire [72:0] packed_data;
    // A full group can be followed by a one- or two-byte terminal.
    // Queue it while the preceding memory word is being serialized.
    wire spill_ready;
    logic [72:0] held_data;
    logic held_valid;
    assign fifo_ready = !held_valid || spill_ready;
    always_ff @(posedge source_clk) begin
        if (!source_release[1] || session) held_valid <= 1'b0;
        else if (fifo_ready) begin
            held_valid <= in_valid && flush && (!in_last || input_certified);
            held_data <= {in_last, in_last ? offset : 3'd7, in_q == 8'd160, 4'd0, next_word};
        end
    end
    pilot_spool pilot_spill (
        .clk(source_clk), .clear(!source_release[1] || session), .enable(source_release[1]),
        .in_valid(held_valid), .in_data(held_data), .in_ready(spill_ready), .overflow(spill_error),
        .out_valid(push), .out_data(packed_data), .out_ready(packed_ready)
    );
    result_cdc #(.WIDTH(73), .ADDRESS_BITS(5)) words (
        .reset_n, .source_clk,
        .source_valid(push), .source_data(packed_data),
        .source_ready(packed_ready), .sink_clk, .sink_ready(out_ready),
        .sink_valid(out_valid), .sink_data(out_data)
    );
endmodule
