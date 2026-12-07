`timescale 1ns/1ps

// Adjacent samples per beat. Each chroma row pair arrives even row first
// at each x. Pairs in different columns may be processed independently.
module prores_plane_to_nv12 #(
    parameter bit CHROMA = 0,
    parameter int ROW_SAMPLES = 1920,
    parameter int LANES = 4
) (
    input logic clk, reset,
    input logic in_valid,
    output logic in_ready,
    input logic [12:0] in_x, in_y,
    input logic [10*LANES-1:0] in_data,
    output logic out_valid,
    input logic out_ready,
    output logic [12:0] out_x, out_y,
    output logic [8*LANES-1:0] out_data
);
    function automatic logic [7:0] reduce_depth(input logic [9:0] sample);
        logic [8:0] rounded;
        rounded = 9'((11'(sample) + 11'd2) >> 2);
        return rounded[8] ? 8'd255 : rounded[7:0];
    endfunction

    function automatic logic [7:0] average_pair(input logic [9:0] upper, lower);
        logic [8:0] rounded;
        rounded = 9'((11'(upper) + 11'(lower) + 11'd4) >> 3);
        return rounded[8] ? 8'd255 : rounded[7:0];
    endfunction

    wire advance = !out_valid || out_ready;
    if (CHROMA) begin : chroma_plane
        localparam int LANE_BITS = $clog2(LANES);
        localparam int ADDR_WIDTH = $clog2(ROW_SAMPLES/LANES);
        (* ram_style = "block" *) logic [10*LANES-1:0] previous_row [0:ROW_SAMPLES/LANES-1];
        logic [10*LANES-1:0] even_samples, odd_samples;
        logic [12:0] odd_x, odd_y;
        logic pending;
        wire [ADDR_WIDTH-1:0] address = in_x[LANE_BITS+:ADDR_WIDTH];
        wire take = in_valid && in_ready;
        assign in_ready = !reset && (!pending || advance);

        always_ff @(posedge clk) begin
            if (take && !in_y[0]) previous_row[address] <= in_data;
            if (take && in_y[0]) even_samples <= previous_row[address];
        end

        always_ff @(posedge clk) begin
            if (reset) begin
                pending <= 0;
                out_valid <= 0;
            end else begin
                if (advance) begin
                    out_valid <= pending;
                    if (pending) begin
                        out_x <= odd_x;
                        out_y <= odd_y >> 1;
                        for (int lane = 0; lane < LANES; lane++)
                            out_data[8*lane+:8] <= average_pair(even_samples[10*lane+:10],
                                                               odd_samples[10*lane+:10]);
                    end
                end
                if (in_ready) begin
                    pending <= take && in_y[0];
                    if (take && in_y[0]) begin
                        odd_samples <= in_data;
                        odd_x <= in_x;
                        odd_y <= in_y;
                    end
                end
            end
        end
    end else begin : luma_plane
        assign in_ready = !reset && advance;
        always_ff @(posedge clk) begin
            if (reset) out_valid <= 0;
            else if (advance) begin
                out_valid <= in_valid;
                if (in_valid) begin
                    out_x <= in_x;
                    out_y <= in_y;
                    for (int lane = 0; lane < LANES; lane++)
                        out_data[8*lane+:8] <= reduce_depth(in_data[10*lane+:10]);
                end
            end
        end
    end
endmodule
