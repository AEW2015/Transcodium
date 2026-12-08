// Shared-chroma q120 tile with synchronous predictor borders.
module av1_camera_buffered_autoborders #(
    parameter int CAPACITY = 32768,
    localparam int ADDR_BITS = CAPACITY < 2 ? 1 : $clog2(CAPACITY)
) (
    input  logic clk, rst,
    input  logic tile_init_valid,
    output logic tile_init_ready,
    input  logic tile_enable_update,
    output logic [4:0] block_x,
    output logic [5:0] block_y,
    input  logic [2:0] pixel_valid,
    output logic [2:0] pixel_ready,
    input  logic [31:0] samples [3],
    output logic [2:0] recon_valid,
    input  logic [2:0] recon_ready,
    output logic [4:0] recon_x [3], recon_y [3],
    output logic [31:0] recon_pixels [3],
    output logic [2:0] recon_last, summary_valid,
    input  logic [2:0] summary_ready,
    output logic [2:0] summary_nonzero,
    output logic signed [20:0] summary_dc [3],
    output logic out_valid,
    input  logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last,
    output logic [ADDR_BITS:0] tile_length,
    output logic tile_error
);
    logic [2:0] border_valid, border_ready;
    logic [255:0] top_border [3], left_border [3];

    for (genvar p = 0; p < 3; ++p) begin : borders
        localparam int SIZE = p == 0 ? 32 : 16;
        logic [8*SIZE-1:0] top_edge, left_edge;
        assign top_border[p] = 256'(top_edge);
        assign left_border[p] = 256'(left_edge);
        av1_camera_border_store #(.SIZE(SIZE)) store (
            .clk, .rst, .tile_start(tile_init_valid && tile_init_ready),
            .request_valid(border_ready[p]), .block_x, .block_y,
            .border_valid(border_valid[p]), .border_ready(border_ready[p]),
            .top_border(top_edge), .left_border(left_edge),
            .recon_fire(recon_valid[p] && recon_ready[p]), .recon_x(recon_x[p]),
            .recon_y(recon_y[p]), .recon_pixels(recon_pixels[p]), .recon_last(recon_last[p])
        );
    end

    av1_camera_buffered_tile #(.CAPACITY(CAPACITY)) tile (.*);
endmodule
