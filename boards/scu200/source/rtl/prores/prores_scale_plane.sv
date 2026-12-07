`timescale 1ns/1ps

// Downscale each addressed eight-sample ProRes row before writing the HD surface.
// Each x is eight-aligned and the decoder visits its rows in increasing order.
module prores_scale_plane #(
    parameter bit CHROMA = 0,
    parameter int WIDTH = 3840
) (
    input logic clk, reset,
    input logic in_valid,
    output logic in_ready,
    input logic [12:0] in_x, in_y,
    input logic [79:0] in_data,
    output logic idle, out_valid,
    input logic out_ready,
    output logic [12:0] out_x, out_y,
    output logic [31:0] out_data
);
    localparam int ADDRESS_BITS = $clog2(WIDTH / 8);
    (* ram_style = "block" *) logic [79:0] upper_rows [0:WIDTH/8-1];
    logic [79:0] upper, lower;
    logic [12:0] x, y;
    logic pair_valid;
    wire advance = !out_valid || out_ready;
    wire accept = in_valid && in_ready;
    wire [ADDRESS_BITS-1:0] address = in_x[ADDRESS_BITS+2:3];

    function automatic logic [7:0] rounded_sample(input logic [9:0] sample);
        logic [8:0] shifted;
        shifted = 9'((11'(sample) + 11'd2) >> 2);
        return shifted[8] ? 8'd255 : shifted[7:0];
    endfunction

    function automatic logic [7:0] rounded_chroma(input logic [9:0] top, bottom);
        logic [8:0] shifted;
        shifted = 9'((11'(top) + 11'(bottom) + 11'd4) >> 3);
        return shifted[8] ? 8'd255 : shifted[7:0];
    endfunction

    function automatic logic [7:0] box(input logic [8:0] top, bottom);
        logic [9:0] sum;
        sum = 10'(top) + 10'(bottom) + 10'd2;
        return sum[9:2];
    endfunction

    assign in_ready = !reset && advance;
    always_ff @(posedge clk) begin
        if (accept && !in_y[0]) upper_rows[address] <= in_data;
        if (accept && in_y[0]) upper <= upper_rows[address];
    end
    always_ff @(posedge clk) begin
        if (reset) pair_valid <= 0;
        else if (advance) begin
            pair_valid <= accept && in_y[0];
            if (accept && in_y[0]) begin
                lower <= in_data;
                x <= in_x;
                y <= in_y;
            end
        end
    end

    wire [3:0][8:0] horizontal_upper, horizontal_lower;
    for (genvar lane=0; lane<4; lane++) begin : averages
        localparam int LO = 20*lane, HI = LO+10;
        assign horizontal_upper[lane] = 9'(rounded_sample(upper[LO+:10])) +
                                        9'(rounded_sample(upper[HI+:10]));
        if (CHROMA) begin
            assign horizontal_lower[lane] = 9'(rounded_chroma(upper[LO+:10], lower[LO+:10])) +
                                            9'(rounded_chroma(upper[HI+:10], lower[HI+:10]));
        end else begin
            assign horizontal_lower[lane] = 9'(rounded_sample(lower[LO+:10])) +
                                            9'(rounded_sample(lower[HI+:10]));
        end
    end

    if (CHROMA) begin : chroma
        (* ram_style = "block" *) logic [35:0] sums [0:WIDTH/8-1];
        logic [3:0][8:0] top_sum, bottom_sum;
        logic [12:0] bottom_x, bottom_y;
        logic sum_valid;
        wire [ADDRESS_BITS-1:0] column = x[ADDRESS_BITS+2:3];
        assign idle = !(pair_valid || sum_valid || out_valid);
        always_ff @(posedge clk) begin
            if (advance && pair_valid && !y[1]) sums[column] <= horizontal_lower;
            if (advance && pair_valid && y[1]) top_sum <= sums[column];
        end
        always_ff @(posedge clk) begin
            if (reset) begin
                sum_valid <= 0;
                out_valid <= 0;
            end else if (advance) begin
                sum_valid <= pair_valid && y[1];
                if (pair_valid && y[1]) begin
                    bottom_x <= x;
                    bottom_y <= y;
                    bottom_sum <= horizontal_lower;
                end
                out_valid <= sum_valid;
                if (sum_valid) begin
                    out_x <= bottom_x >> 1;
                    out_y <= bottom_y >> 2;
                    for (int lane=0; lane<4; lane++)
                        out_data[8*lane+:8] <= box(top_sum[lane], bottom_sum[lane]);
                end
            end
        end
    end else begin : luma
        assign idle = !(pair_valid || out_valid);
        always_ff @(posedge clk) begin
            if (reset) out_valid <= 0;
            else if (advance) begin
                out_valid <= pair_valid;
                if (pair_valid) begin
                    out_x <= x >> 1;
                    out_y <= y >> 1;
                    for (int lane=0; lane<4; lane++)
                        out_data[8*lane+:8] <= box(horizontal_upper[lane], horizontal_lower[lane]);
                end
            end
        end
    end
endmodule
