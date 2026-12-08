// Three live transform planes per leaf, with the AV1 syntax order preserved.
module av1_camera_overlap_tile #(
    parameter int CAPACITY = 32768,
    localparam int ADDR_BITS = CAPACITY < 2 ? 1 : $clog2(CAPACITY)
) (
    input  logic clk, rst,
    input  logic tile_init_valid,
    output logic tile_init_ready,
    input  logic tile_enable_update,
    output logic [4:0] block_x,
    output logic [5:0] block_y,
    input  logic [2:0] border_valid,
    output logic [2:0] border_ready,
    input  logic [255:0] top_border [3], left_border [3],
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
    typedef enum logic [1:0] {IDLE, WAIT_WRITER, LEAF, DRAIN} state_t;
    state_t state;
    logic writer_init_ready, writer_active, writer_symbol_ready, writer_leaf_ready, writer_error;
    logic start_tile, start_leaf, finish_leaf, end_tile, plane_reset;
    logic [1:0] symbol_plane;
    logic [2:0] plane_tile_ready, plane_error, plane_complete, symbol_valid, symbol_ready;
    logic [2:0] symbol_kind[3];
    logic [4:0] symbol_context[3];
    logic [3:0] symbol_value[3], symbol_alphabet[3];

    assign tile_error = writer_error || (|plane_error);
    assign tile_init_ready = !rst && state == IDLE && writer_init_ready && (&plane_tile_ready) && !tile_error;
    assign start_tile = tile_init_valid && tile_init_ready;
    assign start_leaf = state == WAIT_WRITER && writer_active && !tile_error;
    assign finish_leaf = state == LEAF && (&plane_complete) && !tile_error;
    assign end_tile = block_x == 29 && block_y == 33;
    assign plane_reset = rst || state == DRAIN;

    for (genvar i = 0; i < 3; ++i) begin : planes
        localparam int SIZE = i == 0 ? 32 : 16;
        assign symbol_ready[i] = state == LEAF && symbol_plane == 2'(i) && writer_symbol_ready && !tile_error;
        av1_camera_overlap_plane #(.PLANE(i)) engine (
            .clk, .rst(plane_reset), .start_tile, .start_leaf, .block_x, .block_y,
            .tile_ready(plane_tile_ready[i]), .error(plane_error[i]), .plane_complete(plane_complete[i]),
            .border_valid(border_valid[i]), .border_ready(border_ready[i]),
            .top_border(top_border[i][8*SIZE-1:0]), .left_border(left_border[i][8*SIZE-1:0]),
            .pixel_valid(pixel_valid[i]), .pixel_ready(pixel_ready[i]), .samples(samples[i]),
            .recon_valid(recon_valid[i]), .recon_ready(recon_ready[i]), .recon_x(recon_x[i]), .recon_y(recon_y[i]),
            .recon_pixels(recon_pixels[i]), .recon_last(recon_last[i]),
            .summary_valid(summary_valid[i]), .summary_ready(summary_ready[i]),
            .summary_nonzero(summary_nonzero[i]), .summary_dc(summary_dc[i]),
            .symbol_valid(symbol_valid[i]), .symbol_ready(symbol_ready[i]), .symbol_kind(symbol_kind[i]),
            .symbol_context(symbol_context[i]), .symbol_value(symbol_value[i]), .symbol_alphabet(symbol_alphabet[i])
        );
    end

    av1_dc_camera_tile_writer #(.CAPACITY(CAPACITY)) writer (
        .clk, .rst, .tile_init_valid(start_tile), .tile_init_ready(writer_init_ready), .tile_enable_update,
        .coeff_block_active(writer_active), .block_x, .block_y,
        .coeff_block_finish_valid(finish_leaf), .coeff_block_finish_ready(writer_leaf_ready),
        .in_valid(state == LEAF && symbol_valid[symbol_plane] && !tile_error), .in_ready(writer_symbol_ready),
        .in_size32(symbol_plane == 0), .in_chroma(symbol_plane != 0), .in_kind(symbol_kind[symbol_plane]),
        .in_context(symbol_context[symbol_plane]), .in_value(symbol_value[symbol_plane]),
        .in_alphabet(symbol_alphabet[symbol_plane]), .out_valid, .out_ready, .out_byte, .out_last,
        .tile_length, .tile_error(writer_error)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            symbol_plane <= '0;
        end else begin
            case (state)
                IDLE: if (start_tile) state <= WAIT_WRITER;
                WAIT_WRITER: if (start_leaf) begin
                    symbol_plane <= '0;
                    state <= LEAF;
                end
                LEAF: if (finish_leaf && writer_leaf_ready) begin
                    state <= end_tile ? DRAIN : WAIT_WRITER;
                end else if (symbol_plane < 2 && summary_valid[symbol_plane] && summary_ready[symbol_plane]) begin
                    symbol_plane <= symbol_plane + 2'd1;
                end
                DRAIN: if (out_valid && out_ready && out_last) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
