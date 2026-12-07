`timescale 1ns/1ps
// SPDX-License-Identifier: 0BSD
// Project each addressed 32x32 luma block onto the low 8x8 DCT frequencies.
// Input follows ProRes slice order, in four adjacent visible HD pixels per beat.
// The final eight rows of the cropped bottom block replicate its last row.
module avant_av1_luma_transform (
    input  logic clk, reset,
    input  logic sample_valid,
    output logic sample_ready,
    input  logic [10:0] sample_x, sample_y,
    input  logic [31:0] samples,
    output logic coefficient_valid,
    input  logic coefficient_ready,
    output logic [5:0] tile_x, tile_y,
    output logic [2:0] frequency_y,
    output logic [111:0] coefficients
);
    `include "avant_av1_luma_taps.svh"
    localparam int ROW_DEPTH = 8;
    localparam int OUT_DEPTH = 32;
    logic input_valid, input_ready;
    logic [53:0] input_group, held_group;
    logic second_half;
    wire [53:0] pixel_group = second_half ? held_group : input_group;
    wire [10:0] pixel_x = pixel_group[53:43];
    wire [10:0] pixel_y = pixel_group[42:32];
    wire [4:0] position_x = pixel_x[4:0] + (second_half ? 5'd2 : 5'd0);
    wire [15:0] two_pixels = second_half ? pixel_group[31:16] : pixel_group[15:0];
    logic [3:0] row_queue_level;
    logic product_valid;
    logic [10:0] product_y;
    logic [5:0] product_tile_x;
    logic [4:0] product_x;
    logic signed [20:0] h_product [8][2];
    logic signed [23:0] row_sums [8][8];
    logic [191:0] completed_row;

    avant_av1_transform_fifo #(.WIDTH(54), .DEPTH(64)) incoming (
        .clk, .reset, .in_valid(sample_valid), .in_ready(sample_ready),
        .in_data({sample_x,sample_y,samples}), .out_valid(input_valid), .out_ready(input_ready),
        .out_data(input_group), .level()
    );
    assign input_ready = !second_half && row_queue_level < ROW_DEPTH - 1;
    wire next_group = input_valid && input_ready;
    wire project_pixels = next_group || second_half;
    wire publish_row = product_valid && product_x == 30;
    logic row_valid, row_ready;
    logic [208:0] queued_row;
    avant_av1_transform_fifo #(.WIDTH(209), .DEPTH(ROW_DEPTH)) rows (
        .clk, .reset, .in_valid(publish_row), .in_ready(),
        .in_data({product_tile_x,product_y,completed_row}), .out_valid(row_valid), .out_ready(row_ready),
        .out_data(queued_row), .level(row_queue_level)
    );

    logic [208:0] active_row;
    logic column_active, multiply_valid, multiply_first, multiply_last;
    logic [2:0] vertical_index;
    logic [5:0] multiply_tile_y;
    logic [8:0] multiply_address;
    logic signed [38:0] v_product [8];
    logic [335:0] sums_read, sums_updated;
    logic [111:0] result;
    (* ram_style = "block" *) logic [335:0] column_sums [512];
    wire [10:0] row_y = active_row[202:192];
    wire [8:0] sum_address = {vertical_index, active_row[208:203]};
    wire signed [14:0] v_tap = row_y == 1079 ? dct_cropped_tap(vertical_index) :
                               15'(dct_tap(vertical_index, row_y[4:0]));
    wire last_queued = queued_row[196:192] == 31 || queued_row[202:192] == 1079;
    wire publish_coefficients = multiply_valid && multiply_last;
    logic [5:0] output_level;
    avant_av1_transform_fifo #(.WIDTH(127), .DEPTH(OUT_DEPTH)) output_queue (
        .clk, .reset, .in_valid(publish_coefficients), .in_ready(),
        .in_data({multiply_address[5:0],multiply_tile_y,multiply_address[8:6],result}),
        .out_valid(coefficient_valid), .out_ready(coefficient_ready),
        .out_data({tile_x,tile_y,frequency_y,coefficients}), .level(output_level)
    );
    assign row_ready = !column_active && (!last_queued || output_level <= OUT_DEPTH - 9);

    for (genvar k = 0; k < 8; k++) begin : frequency
        for (genvar lane = 0; lane < 2; lane++) begin : horizontal
            wire signed [8:0] centered = $signed({1'b0,two_pixels[8*lane+:8]}) - 9'sd128;
            wire signed [11:0] tap = dct_tap(3'(k),position_x + 5'(lane));
            always_ff @(posedge clk) if (project_pixels) h_product[k][lane] <= centered * tap;
        end
        wire signed [23:0] h_total = 24'(h_product[k][0]) + 24'(h_product[k][1]);
        wire signed [23:0] row_sum = h_total + (product_x == 0 ? 24'sd0 : row_sums[product_y[2:0]][k]);
        assign completed_row[24*k+:24] = row_sum;
        always_ff @(posedge clk) begin
            if (product_valid) row_sums[product_y[2:0]][k] <= row_sum;
            if (column_active) v_product[k] <= $signed(active_row[24*k+:24]) * v_tap;
        end
        wire signed [41:0] acc = 42'(v_product[k]) +
            (multiply_first ? 42'sd0 : $signed(sums_read[42*k+:42]));
        wire signed [41:0] rounded = (acc + 42'sd8388608) >>> 24;
        assign sums_updated[42*k+:42] = acc;
        assign result[14*k+:14] = rounded[13:0];
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            second_half <= 0;
            product_valid <= 0;
            multiply_valid <= 0;
            column_active <= 0;
        end else begin
            product_valid <= project_pixels;
            if (next_group) begin
                held_group <= input_group;
                second_half <= 1;
            end else if (second_half) second_half <= 0;
            if (project_pixels) begin
                product_x <= position_x;
                product_y <= pixel_y;
                product_tile_x <= pixel_x[10:5];
            end
            if (row_valid && row_ready) begin
                active_row <= queued_row;
                column_active <= 1;
                vertical_index <= 0;
            end else if (column_active) begin
                vertical_index <= vertical_index + 1'b1;
                if (vertical_index == 7) column_active <= 0;
            end
            multiply_valid <= column_active;
            if (column_active) begin
                multiply_address <= sum_address;
                multiply_first <= row_y[4:0] == 0;
                multiply_last <= row_y[4:0] == 31 || row_y == 1079;
                multiply_tile_y <= row_y[10:5];
            end
        end
        if (column_active) sums_read <= column_sums[sum_address];
        if (multiply_valid && !multiply_last) column_sums[multiply_address] <= sums_updated;
    end
endmodule

module avant_av1_transform_fifo #(
    parameter int WIDTH = 8,
    parameter int DEPTH = 8,
    localparam int ADDRESS_BITS = $clog2(DEPTH)
) (
    input logic clk, reset,
    input logic in_valid,
    output logic in_ready,
    input logic [WIDTH-1:0] in_data,
    output logic out_valid,
    input logic out_ready,
    output logic [WIDTH-1:0] out_data,
    output logic [ADDRESS_BITS:0] level
);
    logic [ADDRESS_BITS-1:0] head, tail;
    (* ram_style = "distributed" *) logic [WIDTH-1:0] elements [DEPTH];
    wire push = in_valid && in_ready;
    wire pop = out_valid && out_ready;
    assign in_ready = !reset && level < DEPTH;
    assign out_valid = !reset && level != 0;
    assign out_data = elements[head];
    always_ff @(posedge clk) begin
        if (reset) begin
            head <= 0;
            tail <= 0;
            level <= 0;
        end else begin
            if (push) begin
                elements[tail] <= in_data;
                tail <= tail + 1'b1;
            end
            if (pop) head <= head + 1'b1;
            case ({push,pop})
                2'b10: level <= level + 1'b1;
                2'b01: level <= level - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
