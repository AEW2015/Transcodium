// Adapt the same camera timing bench to the shared-chroma implementation.
module av1_camera_overlap_tb #(parameter int FIFO_CAPACITY = 512) (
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
    assign quantized_last_seen[0] = dut.luma.engine.scanned.quantized_valid &&
                                    dut.luma.engine.scanned.quantized_ready &&
                                    dut.luma.engine.scanned.quantized_last;
    assign symbol_waiting[0] = dut.luma_symbol_valid && !dut.luma_symbol_ready;
    assign chroma_quantized = dut.chroma.engine.scanned.quantized_valid &&
                              dut.chroma.engine.scanned.quantized_ready &&
                              dut.chroma.engine.scanned.quantized_last;
    assign chroma_waiting = dut.chroma_symbol_valid && !dut.chroma_symbol_ready;
    assign quantized_last_seen[1] = chroma_quantized && !dut.chroma.plane;
    assign quantized_last_seen[2] = chroma_quantized && dut.chroma.plane;
    assign symbol_waiting[1] = chroma_waiting && !dut.chroma.plane;
    assign symbol_waiting[2] = chroma_waiting && dut.chroma.plane;
    av1_camera_buffered_tile #(.CHROMA_FIFO_CAPACITY(FIFO_CAPACITY)) dut (.tile_enable_update(1'b1), .*);
endmodule
