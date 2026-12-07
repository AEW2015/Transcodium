`timescale 1ns/1ps

// Reduce a converted component directly to 2:1-scaled block sums. At
// each horizontal position, the even row precedes the following odd row.
module spatial_plane_sums #(
    parameter int COMPONENT_WIDTH = 3840,
    parameter int BLOCK_SHIFT = 6
) (
    input  logic clk, reset,
    input  logic in_valid,
    input  logic [12:0] in_x, in_y,
    input  logic [63:0] in_data,
    input  logic clear_valid,
    input  logic [10:0] clear_address,
    input  logic read_valid,
    input  logic [10:0] read_address,
    output logic [19:0] read_sum
);
    localparam int LINE_WORDS = COMPONENT_WIDTH / 8;
    localparam int LINE_ADDRESS_BITS = $clog2(LINE_WORDS);
    localparam int BLOCKS = 2040;

    wire [LINE_ADDRESS_BITS-1:0] line_address = in_x[3+:LINE_ADDRESS_BITS];
    wire [10:0] block_row = 11'(in_y >> BLOCK_SHIFT);
    wire [10:0] block_column = 11'(in_x >> BLOCK_SHIFT);
    wire [10:0] input_block = (block_row << 6) - (block_row << 2) + block_column;
    logic [35:0] horizontal, upper, lower;
    logic [10:0] pair_block, update_block, previous_block;
    logic pair_valid, update_valid, previous_valid;
    logic [9:0] update_delta;
    logic [19:0] previous_sum;
    logic [7:0] scaled [4];

    (* ram_style = "block" *) logic [35:0] line [LINE_WORDS];
    (* ram_style = "block" *) logic [19:0] sums [BLOCKS];

    for (genvar lane = 0; lane < 4; lane++) begin : scale
        wire [9:0] rounded = 10'(upper[9*lane+:9]) + 10'(lower[9*lane+:9]) + 10'd2;
        assign horizontal[9*lane+:9] =
            9'(in_data[16*lane+:8]) + 9'(in_data[16*lane+8+:8]);
        assign scaled[lane] = rounded[9:2];
    end

    // A block receives consecutive updates when the reconstructed rows
    // belong to the same slice. Forward a simultaneous BRAM write to the
    // following update so its result is independent of RAM collision mode.
    wire [19:0] old_sum = previous_valid && previous_block == update_block ?
                          previous_sum : read_sum;
    wire [19:0] next_sum = old_sum + 20'(update_delta);
    wire write_sum = clear_valid || (update_valid && !reset);
    wire [10:0] write_address = clear_valid ? clear_address : update_block;
    wire [19:0] write_data = clear_valid ? 20'd0 : next_sum;
    wire [10:0] sum_address = read_valid ? read_address : pair_block;

    always_ff @(posedge clk) begin
        if (in_valid && !reset) begin
            if (!in_y[0]) line[line_address] <= horizontal;
            else begin
                upper <= line[line_address];
                lower <= horizontal;
                pair_block <= input_block;
            end
        end
        if (read_valid || pair_valid) read_sum <= sums[sum_address];
        if (write_sum) sums[write_address] <= write_data;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            pair_valid <= 0;
            update_valid <= 0;
            previous_valid <= 0;
        end else begin
            pair_valid <= in_valid && in_y[0];
            update_valid <= pair_valid;
            previous_valid <= update_valid;
            if (pair_valid) begin
                update_block <= pair_block;
                update_delta <= (10'(scaled[0]) + 10'(scaled[1])) +
                                (10'(scaled[2]) + 10'(scaled[3]));
            end
            if (update_valid) begin
                previous_block <= update_block;
                previous_sum <= next_sum;
            end
        end
    end
endmodule
