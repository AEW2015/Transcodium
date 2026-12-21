// Join a mixed-size tile's DC prediction, reconstruction, and coefficient range coding.
module av1_dc_coeff_tile #(
    parameter int CAPACITY = 32768,
    localparam int ADDR_BITS = $clog2(CAPACITY)
) (
    input  logic clk, rst,
    input  logic tile_init_valid,
    output logic tile_init_ready,
    input  logic [7:0] tile_base_qindex,
    input  logic tile_enable_update,
    input  logic tile_finish_valid,
    output logic tile_finish_ready,
    input  logic border_valid,
    output logic border_ready,
    input  logic [255:0] top_border, left_border,
    input  logic top_available, left_available, tile_top, tile_left,
    input  logic chroma,
    input  logic [1:0] dc_sign_context,
    input  logic [3:0] txb_skip_context,
    input  logic pixel_valid,
    output logic pixel_ready,
    input  logic [31:0] samples,
    input  logic [7:0] dc_qindex, ac_qindex,
    input  logic [5:0] frequency_count,
    output logic recon_valid,
    input  logic recon_ready,
    output logic [4:0] recon_x, recon_y,
    output logic [31:0] recon_pixels,
    output logic recon_last,
    output logic summary_valid,
    input  logic summary_ready,
    output logic summary_nonzero,
    output logic signed [20:0] summary_dc,
    output logic out_valid,
    input  logic out_ready,
    output logic [7:0] out_byte,
    output logic out_last,
    output logic [ADDR_BITS:0] tile_length,
    output logic tile_error
);
    logic tile_active, block_pending, plane, pixels_retired, symbols_retired, block_error;
    logic can_begin, begin_block, pixel_last_fire, done_fire;
    logic writer_init_ready, writer_finish_ready, writer_symbol_ready, writer_error;
    logic [1:0] lane_border_ready, lane_pixel_ready, lane_recon_valid, lane_recon_last;
    logic [1:0] lane_symbol_valid, lane_symbol_chroma, lane_done_valid, lane_done_error;
    logic [1:0] lane_done_ready, lane_done_nonzero;
    logic signed [20:0] lane_done_dc[2];
    logic [4:0] lane_recon_x[2], lane_recon_y[2], lane_symbol_context[2];
    logic [31:0] lane_recon_pixels[2];
    logic [2:0] lane_symbol_kind[2];
    logic [3:0] lane_symbol_value[2], lane_symbol_alphabet[2];

    assign tile_error = writer_error || block_error;
    assign tile_init_ready = !rst && !tile_active && writer_init_ready && !tile_error;
    assign tile_finish_ready = !rst && tile_active && !block_pending && writer_finish_ready && !tile_error;
    assign can_begin = !rst && tile_active && !block_pending && !tile_finish_valid && !tile_error;
    assign border_ready = can_begin && lane_border_ready[chroma];
    assign begin_block = border_valid && border_ready;
    assign pixel_ready = block_pending && lane_pixel_ready[plane];
    assign recon_valid = block_pending && lane_recon_valid[plane];
    assign recon_x = lane_recon_x[plane];
    assign recon_y = lane_recon_y[plane];
    assign recon_pixels = lane_recon_pixels[plane];
    assign recon_last = lane_recon_last[plane];
    assign pixel_last_fire = recon_valid && recon_ready && recon_last;
    assign summary_valid = block_pending && lane_done_valid[plane] && !lane_done_error[plane] && !tile_error;
    assign summary_nonzero = lane_done_nonzero[plane];
    assign summary_dc = lane_done_dc[plane];
    assign done_fire = lane_done_valid[plane] && lane_done_ready[plane];

    for (genvar lane = 0; lane < 2; lane++) begin : block_lanes
        localparam int SIZE = lane == 0 ? 32 : 16;
        localparam logic CHROMA = 1'(lane);
        assign lane_done_ready[lane] = block_pending && plane == CHROMA && (summary_ready || lane_done_error[lane]);
        av1_dc_entropy_block #(.SIZE(SIZE)) engine (
            .clk, .rst, .border_valid(border_valid && can_begin && chroma == CHROMA),
            .border_ready(lane_border_ready[lane]), .top_border(top_border[8*SIZE-1:0]),
            .left_border(left_border[8*SIZE-1:0]), .top_available, .left_available, .tile_top, .tile_left,
            .chroma(CHROMA), .dc_sign_context, .txb_skip_context,
            .pixel_valid(pixel_valid && block_pending && plane == CHROMA), .pixel_ready(lane_pixel_ready[lane]),
            .samples, .dc_qindex, .ac_qindex, .frequency_count,
            .block_active(), .prediction_dc(), .accepted_nonzero(),
            .recon_valid(lane_recon_valid[lane]), .recon_ready(recon_ready && block_pending && plane == CHROMA),
            .recon_x(lane_recon_x[lane]), .recon_y(lane_recon_y[lane]),
            .recon_pixels(lane_recon_pixels[lane]), .recon_last(lane_recon_last[lane]),
            .symbol_valid(lane_symbol_valid[lane]),
            .symbol_ready(writer_symbol_ready && block_pending && plane == CHROMA),
            .symbol_kind(lane_symbol_kind[lane]), .symbol_context(lane_symbol_context[lane]),
            .symbol_value(lane_symbol_value[lane]), .symbol_alphabet(lane_symbol_alphabet[lane]),
            .symbol_chroma(lane_symbol_chroma[lane]), .done_valid(lane_done_valid[lane]),
            .done_ready(lane_done_ready[lane]), .done_error(lane_done_error[lane]),
            .done_nonzero(lane_done_nonzero[lane]), .done_dc(lane_done_dc[lane])
        );
    end

    av1_coeff_tile_writer #(.CAPACITY(CAPACITY)) writer (
        .clk, .rst, .tile_init_valid(tile_init_valid && !tile_active && !tile_error),
        .tile_init_ready(writer_init_ready), .tile_base_qindex, .tile_enable_update,
        .tile_finish_valid(tile_finish_valid && tile_active && !block_pending && !tile_error),
        .tile_finish_ready(writer_finish_ready),
        .in_valid(block_pending && lane_symbol_valid[plane]), .in_ready(writer_symbol_ready),
        .in_size32(!plane), .in_chroma(lane_symbol_chroma[plane]), .in_kind(lane_symbol_kind[plane]),
        .in_context(lane_symbol_context[plane]), .in_value(lane_symbol_value[plane]),
        .in_alphabet(lane_symbol_alphabet[plane]), .out_valid, .out_ready, .out_byte, .out_last,
        .tile_length, .tile_error(writer_error)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            tile_active <= 0;
            block_pending <= 0;
            block_error <= 0;
            pixels_retired <= 0;
            symbols_retired <= 0;
        end else begin
            if (tile_init_valid && tile_init_ready) tile_active <= 1;
            if (tile_finish_valid && tile_finish_ready) tile_active <= 0;
            if (begin_block) begin
                block_pending <= 1;
                plane <= chroma;
                pixels_retired <= 0;
                symbols_retired <= 0;
            end else begin
                if (pixel_last_fire) pixels_retired <= 1;
                if (done_fire) begin
                    symbols_retired <= 1;
                    if (lane_done_error[plane]) block_error <= 1;
                end
                if ((pixels_retired || pixel_last_fire) && (symbols_retired || done_fire)) block_pending <= 0;
            end
        end
    end
endmodule
