// Identical testbench ports for the sealed serial and overlapped tile engines.
module av1_camera_overlap_tb #(parameter int SERIAL = 0) (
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
    if (SERIAL != 0) begin : serial
        logic [1:0] plane;
        logic border_accept, pixel_accept, recon_offer, last, summary_offer, nonzero;
        logic [4:0] x, y;
        logic [31:0] pixel;
        logic signed [20:0] dc;
        logic [1:0] quantized;
        logic entropy_wait;
        assign quantized[0] = dut.transform_lane[0].engine.scanned.quantized_valid &&
                              dut.transform_lane[0].engine.scanned.quantized_ready &&
                              dut.transform_lane[0].engine.scanned.quantized_last;
        assign quantized[1] = dut.transform_lane[1].engine.scanned.quantized_valid &&
                              dut.transform_lane[1].engine.scanned.quantized_ready &&
                              dut.transform_lane[1].engine.scanned.quantized_last;
        assign entropy_wait = dut.active && dut.lane_symbol_valid[dut.lane] && !dut.writer_symbol_ready;
        for (genvar p = 0; p < 3; ++p) begin : mux
            assign border_ready[p] = plane == 2'(p) && border_accept;
            assign pixel_ready[p] = plane == 2'(p) && pixel_accept;
            assign recon_valid[p] = plane == 2'(p) && recon_offer;
            assign recon_x[p] = x;
            assign recon_y[p] = y;
            assign recon_pixels[p] = pixel;
            assign recon_last[p] = plane == 2'(p) && last;
            assign summary_valid[p] = plane == 2'(p) && summary_offer;
            assign summary_nonzero[p] = plane == 2'(p) && nonzero;
            assign summary_dc[p] = dc;
            assign quantized_last_seen[p] = plane == 2'(p) && quantized[p != 0];
            assign symbol_waiting[p] = plane == 2'(p) && entropy_wait;
        end
        av1_dc_live_camera_tile dut (
            .clk, .rst, .tile_init_valid, .tile_init_ready, .tile_enable_update(1'b1),
            .block_plane(plane), .block_x, .block_y, .border_valid(border_valid[plane]), .border_ready(border_accept),
            .top_border(top_border[plane]), .left_border(left_border[plane]),
            .pixel_valid(pixel_valid[plane]), .pixel_ready(pixel_accept), .samples(samples[plane]),
            .recon_valid(recon_offer), .recon_ready(recon_ready[plane]), .recon_x(x), .recon_y(y),
            .recon_pixels(pixel), .recon_last(last), .summary_valid(summary_offer),
            .summary_ready(summary_ready[plane]), .summary_nonzero(nonzero), .summary_dc(dc),
            .out_valid, .out_ready, .out_byte, .out_last, .tile_length, .tile_error
        );
    end else begin : overlap
        for (genvar p = 0; p < 3; ++p) begin : probe
            assign quantized_last_seen[p] = dut.planes[p].engine.engine.scanned.quantized_valid &&
                                            dut.planes[p].engine.engine.scanned.quantized_ready &&
                                            dut.planes[p].engine.engine.scanned.quantized_last;
            assign symbol_waiting[p] = dut.symbol_valid[p] && !dut.symbol_ready[p];
        end
        av1_camera_overlap_tile dut (.tile_enable_update(1'b1), .*);
    end
endmodule
