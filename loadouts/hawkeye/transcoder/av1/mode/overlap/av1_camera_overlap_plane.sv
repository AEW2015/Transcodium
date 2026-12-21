// A camera transform engine with one outstanding plane block per leaf.
module av1_camera_overlap_plane #(
    parameter int PLANE = 0,
    localparam bit CHROMA = PLANE != 0,
    localparam int SIZE = CHROMA ? 16 : 32
) (
    input logic clk, rst,
    input logic start_tile, start_leaf,
    output logic tile_ready, error,
    output logic plane_complete,
    input logic [4:0] block_x,
    input logic [5:0] block_y,

    input logic border_valid,
    output logic border_ready,
    input logic [8*SIZE-1:0] top_border, left_border,
    input logic pixel_valid,
    output logic pixel_ready,
    input logic [31:0] samples,
    output logic recon_valid,
    input logic recon_ready,
    output logic [4:0] recon_x, recon_y,
    output logic [31:0] recon_pixels,
    output logic recon_last,
    output logic summary_valid,
    input logic summary_ready,
    output logic summary_nonzero,
    output logic signed [20:0] summary_dc,

    output logic symbol_valid,
    input logic symbol_ready,
    output logic [2:0] symbol_kind,
    output logic [4:0] symbol_context,
    output logic [3:0] symbol_value, symbol_alphabet
);
    typedef enum logic [1:0] {WAIT_LEAF, BORDER, ENCODE} state_t;
    state_t state;
    logic ctx_valid, ctx_retire_ready, neighbor_error, engine_error, fault;
    logic engine_border_ready, engine_summary_valid, engine_pixel_ready, engine_recon_valid;
    logic begin_block, active, recon_fire, summary_fire, recon_done, summary_done;
    logic [3:0] skip_context;
    logic [1:0] sign_context;

    assign error = fault || neighbor_error;
    assign active = state == ENCODE && !error;
    assign border_ready = state == BORDER && ctx_valid && engine_border_ready && !error;
    assign begin_block = border_valid && border_ready;
    assign recon_valid = active && engine_recon_valid;
    assign recon_fire = recon_valid && recon_ready && recon_last;
    assign summary_valid = active && engine_summary_valid && ctx_retire_ready && !engine_error;
    assign summary_fire = summary_valid && summary_ready;
    assign pixel_ready = active && engine_pixel_ready;

    // The dedicated instance uses only this plane's context state. A tile
    // drain resets it because the other two planes have their own instances.
    av1_coeff_neighbors neighbors (
        .clk, .rst, .tile_start_valid(start_tile), .tile_start_ready(tile_ready),
        .tile_complete(), .tile_error(neighbor_error), .block_start_valid(start_leaf),
        .block_start_ready(), .block_plane(2'(PLANE)), .block_x, .block_y,
        .context_valid(ctx_valid), .context_ready(begin_block), .skip_context,
        .dc_sign_context(sign_context), .block_retire_valid(summary_fire),
        .block_retire_ready(ctx_retire_ready), .retire_nonzero(summary_nonzero), .retire_dc(summary_dc)
    );

    av1_dc_entropy_block #(.SIZE(SIZE)) engine (
        .clk, .rst, .border_valid(border_valid && state == BORDER && ctx_valid && !error),
        .border_ready(engine_border_ready), .top_border, .left_border, .top_available(block_y != 0),
        .left_available(block_x != 0), .tile_top(block_y == 0), .tile_left(block_x == 0),
        .chroma(CHROMA), .dc_sign_context(sign_context), .txb_skip_context(skip_context),
        .pixel_valid(pixel_valid && active), .pixel_ready(engine_pixel_ready), .samples,
        .dc_qindex(8'd120), .ac_qindex(8'd120), .frequency_count(CHROMA ? 6'd10 : 6'd20),
        .block_active(), .prediction_dc(), .recon_valid(engine_recon_valid),
        .recon_ready(recon_ready && active), .recon_x, .recon_y, .recon_pixels, .recon_last, .accepted_nonzero(),
        .symbol_valid, .symbol_ready(symbol_ready && active), .symbol_kind, .symbol_context, .symbol_value,
        .symbol_alphabet, .symbol_chroma(), .done_valid(engine_summary_valid),
        .done_ready(active && (engine_error || (summary_ready && ctx_retire_ready))),
        .done_error(engine_error), .done_nonzero(summary_nonzero), .done_dc(summary_dc)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= WAIT_LEAF;
            plane_complete <= 1'b0;
            fault <= 1'b0;
            recon_done <= 1'b0;
            summary_done <= 1'b0;
        end else begin
            case (state)
                WAIT_LEAF: if (start_leaf) begin
                    state <= BORDER;
                    plane_complete <= 1'b0;
                    recon_done <= 1'b0;
                    summary_done <= 1'b0;
                end
                BORDER: if (begin_block) state <= ENCODE;
                ENCODE: begin
                    if (engine_summary_valid && engine_error) fault <= 1'b1;
                    if (recon_fire) recon_done <= 1'b1;
                    if (summary_fire) summary_done <= 1'b1;
                    if ((recon_done || recon_fire) && (summary_done || summary_fire)) begin
                        state <= WAIT_LEAF;
                        plane_complete <= 1'b1;
                    end
                end
                default: state <= WAIT_LEAF;
            endcase
        end
    end
endmodule
