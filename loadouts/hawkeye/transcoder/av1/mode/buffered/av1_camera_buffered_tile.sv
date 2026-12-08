// Luma and one shared chroma engine overlap while one writer retains AV1 order.
module av1_camera_buffered_tile #(
    parameter int CAPACITY = 32768,
    parameter int CHROMA_FIFO_CAPACITY = 512,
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
    logic start_tile, start_leaf, finish_leaf, end_tile, plane_reset, write_chroma;
    logic luma_tile_ready, luma_error, luma_complete, luma_symbol_valid, luma_symbol_ready;
    logic chroma_tile_ready, chroma_error, chroma_complete, chroma_symbol_valid, chroma_symbol_ready;
    logic queued_valid, queued_ready, queue_empty;
    logic [2:0] luma_kind;
    logic [4:0] luma_context;
    logic [3:0] luma_value, luma_alphabet;
    logic [15:0] chroma_symbol, queued_symbol, writer_symbol;
    logic [127:0] chroma_top[2], chroma_left[2];
    logic [31:0] chroma_samples[2], chroma_pixels[2];
    logic [4:0] chroma_x[2], chroma_y[2];
    logic signed [20:0] chroma_dc[2];

    assign tile_error = writer_error || luma_error || chroma_error;
    assign tile_init_ready = !rst && state == IDLE && writer_init_ready && luma_tile_ready &&
                             chroma_tile_ready && queue_empty && !tile_error;
    assign start_tile = tile_init_valid && tile_init_ready;
    assign start_leaf = state == WAIT_WRITER && writer_active && !tile_error;
    assign finish_leaf = state == LEAF && luma_complete && chroma_complete && queue_empty && !tile_error;
    assign end_tile = block_x == 29 && block_y == 33;
    assign plane_reset = rst || state == DRAIN;
    assign luma_symbol_ready = state == LEAF && !write_chroma && writer_symbol_ready && !tile_error;
    assign queued_ready = state == LEAF && write_chroma && writer_symbol_ready && !tile_error;
    assign writer_symbol = write_chroma ? queued_symbol : {luma_kind, luma_context, luma_value, luma_alphabet};

    for (genvar p = 0; p < 2; ++p) begin : chroma_ports
        assign chroma_top[p] = top_border[p+1][127:0];
        assign chroma_left[p] = left_border[p+1][127:0];
        assign chroma_samples[p] = samples[p+1];
        assign recon_x[p+1] = chroma_x[p];
        assign recon_y[p+1] = chroma_y[p];
        assign recon_pixels[p+1] = chroma_pixels[p];
        assign summary_dc[p+1] = chroma_dc[p];
    end

    av1_camera_overlap_plane #(.PLANE(0)) luma (
        .clk, .rst(plane_reset), .start_tile, .start_leaf, .block_x, .block_y,
        .tile_ready(luma_tile_ready), .error(luma_error), .plane_complete(luma_complete),
        .border_valid(border_valid[0]), .border_ready(border_ready[0]),
        .top_border(top_border[0]), .left_border(left_border[0]),
        .pixel_valid(pixel_valid[0]), .pixel_ready(pixel_ready[0]), .samples(samples[0]),
        .recon_valid(recon_valid[0]), .recon_ready(recon_ready[0]),
        .recon_x(recon_x[0]), .recon_y(recon_y[0]), .recon_pixels(recon_pixels[0]), .recon_last(recon_last[0]),
        .summary_valid(summary_valid[0]), .summary_ready(summary_ready[0]),
        .summary_nonzero(summary_nonzero[0]), .summary_dc(summary_dc[0]),
        .symbol_valid(luma_symbol_valid), .symbol_ready(luma_symbol_ready), .symbol_kind(luma_kind),
        .symbol_context(luma_context), .symbol_value(luma_value), .symbol_alphabet(luma_alphabet)
    );

    av1_camera_shared_chroma chroma (
        .clk, .rst(plane_reset), .start_tile, .start_leaf, .block_x, .block_y,
        .tile_ready(chroma_tile_ready), .error(chroma_error), .leaf_complete(chroma_complete),
        .border_valid(border_valid[2:1]), .border_ready(border_ready[2:1]),
        .top_border(chroma_top), .left_border(chroma_left), .pixel_valid(pixel_valid[2:1]),
        .pixel_ready(pixel_ready[2:1]), .samples(chroma_samples), .recon_valid(recon_valid[2:1]),
        .recon_ready(recon_ready[2:1]), .recon_x(chroma_x), .recon_y(chroma_y), .recon_pixels(chroma_pixels),
        .recon_last(recon_last[2:1]), .summary_valid(summary_valid[2:1]), .summary_ready(summary_ready[2:1]),
        .summary_nonzero(summary_nonzero[2:1]), .summary_dc(chroma_dc), .symbol_valid(chroma_symbol_valid),
        .symbol_ready(chroma_symbol_ready), .symbol_data(chroma_symbol)
    );

    av1_camera_symbol_fifo #(.CAPACITY(CHROMA_FIFO_CAPACITY)) chroma_queue (
        .clk, .rst(plane_reset), .in_valid(chroma_symbol_valid), .in_ready(chroma_symbol_ready),
        .in_symbol(chroma_symbol), .out_valid(queued_valid), .out_ready(queued_ready),
        .out_symbol(queued_symbol), .empty(queue_empty)
    );

    av1_dc_camera_tile_writer #(.CAPACITY(CAPACITY)) writer (
        .clk, .rst, .tile_init_valid(start_tile), .tile_init_ready(writer_init_ready), .tile_enable_update,
        .coeff_block_active(writer_active), .block_x, .block_y,
        .coeff_block_finish_valid(finish_leaf), .coeff_block_finish_ready(writer_leaf_ready),
        .in_valid(state == LEAF && (write_chroma ? queued_valid : luma_symbol_valid) && !tile_error),
        .in_ready(writer_symbol_ready), .in_size32(!write_chroma), .in_chroma(write_chroma),
        .in_kind(writer_symbol[15:13]), .in_context(writer_symbol[12:8]),
        .in_value(writer_symbol[7:4]), .in_alphabet(writer_symbol[3:0]),
        .out_valid, .out_ready, .out_byte, .out_last, .tile_length, .tile_error(writer_error)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            write_chroma <= 1'b0;
        end else begin
            case (state)
                IDLE: if (start_tile) state <= WAIT_WRITER;
                WAIT_WRITER: if (start_leaf) begin
                    write_chroma <= 1'b0;
                    state <= LEAF;
                end
                LEAF: if (finish_leaf && writer_leaf_ready) begin
                    state <= end_tile ? DRAIN : WAIT_WRITER;
                end else if (summary_valid[0] && summary_ready[0]) begin
                    write_chroma <= 1'b1;
                end
                DRAIN: if (out_valid && out_ready && out_last) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
