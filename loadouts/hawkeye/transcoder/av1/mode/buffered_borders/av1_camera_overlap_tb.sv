// Exercise the unchanged camera bench with hardware-generated buffered-tile edges.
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
    logic chroma_quantized, chroma_waiting;
    av1_camera_buffered_autoborders dut (
        .clk, .rst, .tile_init_valid, .tile_init_ready, .tile_enable_update(1'b1), .block_x, .block_y,
        .pixel_valid, .pixel_ready, .samples, .recon_valid, .recon_ready, .recon_x, .recon_y,
        .recon_pixels, .recon_last, .summary_valid, .summary_ready, .summary_nonzero, .summary_dc,
        .out_valid, .out_ready, .out_byte, .out_last, .tile_length, .tile_error
    );

    assign border_ready = dut.border_valid & dut.border_ready;
    assign quantized_last_seen[0] = dut.tile.luma.engine.scanned.quantized_valid &&
                                    dut.tile.luma.engine.scanned.quantized_ready &&
                                    dut.tile.luma.engine.scanned.quantized_last;
    assign symbol_waiting[0] = dut.tile.luma_symbol_valid && !dut.tile.luma_symbol_ready;
    assign chroma_quantized = dut.tile.chroma.engine.scanned.quantized_valid &&
                              dut.tile.chroma.engine.scanned.quantized_ready &&
                              dut.tile.chroma.engine.scanned.quantized_last;
    assign chroma_waiting = dut.tile.chroma_symbol_valid && !dut.tile.chroma_symbol_ready;
    assign quantized_last_seen[1] = chroma_quantized && !dut.tile.chroma.plane;
    assign quantized_last_seen[2] = chroma_quantized && dut.tile.chroma.plane;
    assign symbol_waiting[1] = chroma_waiting && !dut.tile.chroma.plane;
    assign symbol_waiting[2] = chroma_waiting && dut.tile.chroma.plane;

    for (genvar p = 0; p < 3; ++p) begin : check_borders
        always_ff @(posedge clk) begin
            if (border_ready[p] && (!border_valid[p] ||
                dut.top_border[p] != top_border[p] || dut.left_border[p] != left_border[p]))
                $fatal(1, "generated predictor border differs, plane %d x %d y %d", p, block_x, block_y);
        end
    end
endmodule
