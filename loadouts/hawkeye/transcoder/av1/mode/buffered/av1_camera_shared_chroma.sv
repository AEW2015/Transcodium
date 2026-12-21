// The two chroma planes use one transform engine and separate neighbors.
module av1_camera_shared_chroma (
    input logic clk, rst,
    input logic start_tile, start_leaf,
    output logic tile_ready, leaf_complete, error,
    input logic [4:0] block_x,
    input logic [5:0] block_y,
    input logic [1:0] border_valid,
    output logic [1:0] border_ready,
    input logic [127:0] top_border[2], left_border[2],
    input logic [1:0] pixel_valid,
    output logic [1:0] pixel_ready,
    input logic [31:0] samples[2],
    output logic [1:0] recon_valid,
    input logic [1:0] recon_ready,
    output logic [4:0] recon_x[2], recon_y[2],
    output logic [31:0] recon_pixels[2],
    output logic [1:0] recon_last, summary_valid,
    input logic [1:0] summary_ready,
    output logic [1:0] summary_nonzero,
    output logic signed [20:0] summary_dc[2],
    output logic symbol_valid,
    input logic symbol_ready,
    output logic [15:0] symbol_data
);
    typedef enum logic [1:0] {WAIT_LEAF, REQUEST_CONTEXT, BORDER, ENCODE} state_t;
    state_t state;
    logic plane, ctx_start_ready, ctx_valid, ctx_retire_ready, neighbor_error, engine_error, fault;
    logic engine_border_ready, engine_pixel_ready, engine_recon_valid, engine_recon_last;
    logic engine_summary_valid, engine_nonzero;
    logic signed [20:0] engine_dc;
    logic [4:0] engine_x, engine_y, symbol_context;
    logic [31:0] engine_pixels;
    logic [2:0] symbol_kind;
    logic [3:0] symbol_value, symbol_alphabet, skip_context;
    logic [1:0] sign_context;
    logic begin_block, active, recon_fire, summary_fire, recon_done, summary_done;

    assign error = fault || neighbor_error;
    assign active = state == ENCODE && !error;
    assign begin_block = border_valid[plane] && border_ready[plane];
    assign recon_fire = recon_valid[plane] && recon_ready[plane] && engine_recon_last;
    assign summary_fire = summary_valid[plane] && summary_ready[plane];
    assign symbol_data = {symbol_kind, symbol_context, symbol_value, symbol_alphabet};

    for (genvar p = 0; p < 2; ++p) begin : ports
        assign border_ready[p] = plane == 1'(p) && state == BORDER && ctx_valid && engine_border_ready && !error;
        assign pixel_ready[p] = plane == 1'(p) && active && engine_pixel_ready;
        assign recon_valid[p] = plane == 1'(p) && active && engine_recon_valid;
        assign recon_last[p] = recon_valid[p] && engine_recon_last;
        assign recon_x[p] = engine_x;
        assign recon_y[p] = engine_y;
        assign recon_pixels[p] = engine_pixels;
        assign summary_valid[p] = plane == 1'(p) && active && engine_summary_valid && ctx_retire_ready && !engine_error;
        assign summary_nonzero[p] = engine_nonzero;
        assign summary_dc[p] = engine_dc;
    end

    av1_coeff_neighbors neighbors (
        .clk, .rst, .tile_start_valid(start_tile), .tile_start_ready(tile_ready),
        .tile_complete(), .tile_error(neighbor_error), .block_start_valid(state == REQUEST_CONTEXT && !error),
        .block_start_ready(ctx_start_ready), .block_plane(2'd1 + 2'(plane)), .block_x, .block_y,
        .context_valid(ctx_valid), .context_ready(begin_block), .skip_context,
        .dc_sign_context(sign_context), .block_retire_valid(summary_fire),
        .block_retire_ready(ctx_retire_ready), .retire_nonzero(engine_nonzero), .retire_dc(engine_dc)
    );

    av1_dc_entropy_block #(.SIZE(16)) engine (
        .clk, .rst, .border_valid(border_valid[plane] && state == BORDER && ctx_valid && !error),
        .border_ready(engine_border_ready), .top_border(top_border[plane]), .left_border(left_border[plane]),
        .top_available(block_y != 0), .left_available(block_x != 0), .tile_top(block_y == 0), .tile_left(block_x == 0),
        .chroma(1'b1), .dc_sign_context(sign_context), .txb_skip_context(skip_context),
        .pixel_valid(pixel_valid[plane] && active), .pixel_ready(engine_pixel_ready), .samples(samples[plane]),
        .dc_qindex(8'd120), .ac_qindex(8'd120), .frequency_count(6'd10),
        .block_active(), .prediction_dc(), .recon_valid(engine_recon_valid),
        .recon_ready(recon_ready[plane] && active), .recon_x(engine_x), .recon_y(engine_y),
        .recon_pixels(engine_pixels), .recon_last(engine_recon_last), .accepted_nonzero(),
        .symbol_valid, .symbol_ready(symbol_ready && active), .symbol_kind, .symbol_context, .symbol_value,
        .symbol_alphabet, .symbol_chroma(), .done_valid(engine_summary_valid),
        .done_ready(active && (engine_error || (summary_ready[plane] && ctx_retire_ready))),
        .done_error(engine_error), .done_nonzero(engine_nonzero), .done_dc(engine_dc)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= WAIT_LEAF;
            plane <= 1'b0;
            leaf_complete <= 1'b0;
            fault <= 1'b0;
            recon_done <= 1'b0;
            summary_done <= 1'b0;
        end else begin
            case (state)
                WAIT_LEAF: if (start_leaf) begin
                    state <= REQUEST_CONTEXT;
                    plane <= 1'b0;
                    leaf_complete <= 1'b0;
                end
                REQUEST_CONTEXT: if (ctx_start_ready && !error) state <= BORDER;
                BORDER: if (begin_block) begin
                    state <= ENCODE;
                    recon_done <= 1'b0;
                    summary_done <= 1'b0;
                end
                ENCODE: begin
                    if (engine_summary_valid && engine_error) fault <= 1'b1;
                    if (recon_fire) recon_done <= 1'b1;
                    if (summary_fire) summary_done <= 1'b1;
                    if ((recon_done || recon_fire) && (summary_done || summary_fire)) begin
                        if (plane) begin
                            state <= WAIT_LEAF;
                            leaf_complete <= 1'b1;
                        end else begin
                            plane <= 1'b1;
                            state <= REQUEST_CONTEXT;
                        end
                    end
                end
                default: state <= WAIT_LEAF;
            endcase
        end
    end
endmodule
