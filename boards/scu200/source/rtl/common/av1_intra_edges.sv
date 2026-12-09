`timescale 1ns/1ps

// Cache reconstructed edges in the superblock order used by av1_picture_store.
// Coordinates stay in luma units for all three planes. Left edges have one
// slot for each 16-pixel band in the active 64-pixel superblock row.
module av1_intra_edges #(
    parameter int N = 16,
    parameter int WIDTH = 1920,
    localparam int BLOCKS = WIDTH / 16,
    localparam int INDEX = $clog2(BLOCKS)
) (
    input logic clk, reset,
    input logic commit_valid,
    input logic [10:0] commit_x, commit_y,
    input logic [8*N-1:0] bottom_pixels, right_pixels,
    input logic lookup_valid,
    output logic lookup_ready,
    input logic [10:0] lookup_x, lookup_y,
    input logic above_available, left_available,
    output logic edges_valid,
    input logic edges_ready,
    output logic [8*N-1:0] above_pixels, left_pixels
);
    (* ram_style = "block" *) logic [8*N-1:0] above_cache [BLOCKS];
    logic [8*N-1:0] left_cache [4];
    wire [INDEX-1:0] above_read = INDEX'(lookup_x >> 4);
    wire [INDEX-1:0] above_write = INDEX'(commit_x >> 4);
    wire [1:0] left_read = lookup_y[5:4];
    wire [1:0] left_write = commit_y[5:4];
    logic [8*N-1:0] above_q, left_q;
    logic have_above, have_left, forward_above, forward_left;
    logic [8*N-1:0] forwarded_bottom, forwarded_right;

    assign lookup_ready = !reset && (!edges_valid || edges_ready);
    assign above_pixels = !have_above ? {N{8'd127}} :
                          forward_above ? forwarded_bottom : above_q;
    assign left_pixels = !have_left ? {N{8'd129}} :
                         forward_left ? forwarded_right : left_q;

    always_ff @(posedge clk) begin
        if (commit_valid && !reset) begin
            above_cache[above_write] <= bottom_pixels;
            left_cache[left_write] <= right_pixels;
        end
        if (lookup_valid && lookup_ready) begin
            above_q <= above_cache[above_read];
            left_q <= left_cache[left_read];
            have_above <= above_available;
            have_left <= left_available;
            forward_above <= commit_valid && above_write == above_read;
            forward_left <= commit_valid && left_write == left_read;
            forwarded_bottom <= bottom_pixels;
            forwarded_right <= right_pixels;
        end
        if (reset) edges_valid <= 0;
        else if (lookup_ready) edges_valid <= lookup_valid;
    end
endmodule
