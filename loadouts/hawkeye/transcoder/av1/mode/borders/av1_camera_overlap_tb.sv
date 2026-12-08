// Use the overlap camera bench's outer ports to check internally generated edges.
module av1_camera_overlap_tb (
    input logic clk, rst, tile_init_valid,
    output logic tile_init_ready,
    output logic [4:0] block_x,
    output logic [5:0] block_y,
    input logic [2:0] border_valid,
    output logic [2:0] border_ready,
    input logic [255:0] top_border[3], left_border[3],
    input logic [2:0] pixel_valid,
    output logic [2:0] pixel_ready,
    input logic [31:0] samples[3],
    output logic [2:0] recon_valid,
    input logic [2:0] recon_ready,
    output logic [4:0] recon_x[3], recon_y[3],
    output logic [31:0] recon_pixels[3],
    output logic [2:0] recon_last, summary_valid,
    input logic [2:0] summary_ready,
    output logic [2:0] summary_nonzero,
    output logic signed [20:0] summary_dc[3],
    output logic out_valid,
    input logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last,
    output logic [15:0] tile_length,
    output logic tile_error,
    output logic [2:0] quantized_last_seen, symbol_waiting
);
    av1_camera_tile_autoborders dut (
        .clk, .rst, .tile_init_valid, .tile_init_ready, .tile_enable_update(1'b1), .block_x, .block_y,
        .pixel_valid, .pixel_ready, .samples, .recon_valid, .recon_ready, .recon_x, .recon_y,
        .recon_pixels, .recon_last, .summary_valid, .summary_ready, .summary_nonzero, .summary_dc,
        .out_valid, .out_ready, .out_byte, .out_last, .tile_length, .tile_error
    );
    assign border_ready = dut.border_valid & dut.border_ready;
    for (genvar p = 0; p < 3; ++p) begin : probe
        assign quantized_last_seen[p] = dut.tile.planes[p].engine.engine.scanned.quantized_valid &&
                                        dut.tile.planes[p].engine.engine.scanned.quantized_ready &&
                                        dut.tile.planes[p].engine.engine.scanned.quantized_last;
        assign symbol_waiting[p] = dut.tile.symbol_valid[p] && !dut.tile.symbol_ready[p];
        always_ff @(posedge clk) begin
            if (border_ready[p] && (!border_valid[p] ||
                dut.top_border[p] != top_border[p] || dut.left_border[p] != left_border[p]))
                $fatal(1, "generated predictor border differs, plane %d x %d y %d", p, block_x, block_y);
        end
    end
endmodule
