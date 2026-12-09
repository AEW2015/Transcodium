`timescale 1ns/1ps

// Box decimation of an eight-sample component beat. ProRes reconstruction
// supplies each even row before its paired odd row at the same x coordinate.
module prores_down2_plane #(
    parameter int COMPONENT_WIDTH = 3840
) (
    input logic clk, reset,
    input logic in_valid,
    output logic in_ready,
    input logic [12:0] in_x, in_y,
    input logic [63:0] in_data,
    output logic out_valid,
    input logic out_ready,
    output logic [10:0] out_x, out_y,
    output logic [31:0] out_data
);
    localparam int LINE_WORDS = COMPONENT_WIDTH / 8;
    localparam int ADDRESS_BITS = $clog2(LINE_WORDS);
    (* ram_style = "block" *) logic [35:0] line [LINE_WORDS];
    logic [35:0] upper, lower, horizontal;
    logic [10:0] pair_x, pair_y;
    logic pair_valid;

    wire [ADDRESS_BITS-1:0] address = in_x[3+:ADDRESS_BITS];
    wire advance = !out_valid || out_ready;
    wire accept = in_valid && in_ready;
    assign in_ready = advance && !reset;

    for (genvar lane = 0; lane < 4; lane++) begin : pairs
        assign horizontal[lane*9+:9] =
            9'(in_data[lane*16+:8]) + 9'(in_data[lane*16+8+:8]);
        wire [9:0] value = 10'(upper[lane*9+:9]) + 10'(lower[lane*9+:9]) + 10'd2;
        always_ff @(posedge clk)
            if (advance && pair_valid) out_data[lane*8+:8] <= value[9:2];
    end

    always_ff @(posedge clk) begin
        if (accept) begin
            if (in_y[0]) begin
                upper <= line[address];
                lower <= horizontal;
                pair_x <= in_x[11:1];
                pair_y <= in_y[11:1];
            end else line[address] <= horizontal;
        end
        if (reset) begin
            pair_valid <= 0;
            out_valid <= 0;
        end else if (advance) begin
            pair_valid <= accept && in_y[0];
            out_valid <= pair_valid;
            if (pair_valid) begin
                out_x <= pair_x;
                out_y <= pair_y;
            end
        end
    end
endmodule
