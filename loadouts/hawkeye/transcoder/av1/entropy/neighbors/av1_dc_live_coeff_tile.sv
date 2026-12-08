// Coefficient tile with live context state and caller-supplied reconstructed borders.
module av1_dc_live_coeff_tile #(
    parameter int CAPACITY = 32768,
    parameter int BLOCK_COLUMNS = 30,
    parameter int BLOCK_ROWS = 34,
    localparam int ADDR_BITS = $clog2(CAPACITY),
    localparam int X_BITS = BLOCK_COLUMNS < 2 ? 1 : $clog2(BLOCK_COLUMNS),
    localparam int Y_BITS = BLOCK_ROWS < 2 ? 1 : $clog2(BLOCK_ROWS)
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
    input  logic [1:0] block_plane,
    input  logic [X_BITS-1:0] block_x,
    input  logic [Y_BITS-1:0] block_y,
    input  logic [255:0] top_border, left_border,
    input  logic top_available, left_available,
    input  logic [7:0] dc_qindex, ac_qindex,
    input  logic [5:0] frequency_count,
    input  logic pixel_valid,
    output logic pixel_ready,
    input  logic [31:0] samples,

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
    logic coeff_init_ready, coeff_finish_ready, coeff_border_ready, coeff_summary_valid, coeff_error;
    logic state_init_ready, state_block_ready, state_context_valid, state_retire_ready, state_complete, state_error;
    logic context_requested, request_context, context_fire;
    logic [3:0] skip_context;
    logic [1:0] sign_context;
    logic [7:0] saved_dc_qindex, saved_ac_qindex;
    logic [5:0] saved_frequency_count;

    assign tile_error = coeff_error || state_error;
    assign tile_init_ready = coeff_init_ready && state_init_ready && !tile_error;
    assign tile_finish_ready = coeff_finish_ready && state_complete && !tile_error;
    assign request_context = border_valid && coeff_border_ready && !context_requested && !tile_error;
    assign border_ready = context_requested && state_context_valid && coeff_border_ready && !tile_error;
    assign context_fire = border_valid && border_ready;
    assign summary_valid = coeff_summary_valid && state_retire_ready && !tile_error;

    av1_coeff_neighbors #(.BLOCK_COLUMNS(BLOCK_COLUMNS), .BLOCK_ROWS(BLOCK_ROWS)) coefficient_state (
        .clk, .rst, .tile_start_valid(tile_init_valid && coeff_init_ready && !tile_error),
        .tile_start_ready(state_init_ready), .tile_complete(state_complete), .tile_error(state_error),
        .block_start_valid(request_context), .block_start_ready(state_block_ready), .block_plane, .block_x, .block_y,
        .context_valid(state_context_valid), .context_ready(context_fire), .skip_context, .dc_sign_context(sign_context),
        .block_retire_valid(coeff_summary_valid && summary_ready && !tile_error), .block_retire_ready(state_retire_ready),
        .retire_nonzero(summary_nonzero), .retire_dc(summary_dc)
    );

    av1_dc_coeff_tile #(.CAPACITY(CAPACITY)) tile (
        .clk, .rst, .tile_init_valid(tile_init_valid && state_init_ready && !tile_error), .tile_init_ready(coeff_init_ready),
        .tile_base_qindex, .tile_enable_update, .tile_finish_valid(tile_finish_valid && state_complete && !tile_error),
        .tile_finish_ready(coeff_finish_ready),
        .border_valid(border_valid && context_requested && state_context_valid && !tile_error), .border_ready(coeff_border_ready),
        .top_border, .left_border, .top_available, .left_available, .tile_top(block_y == 0), .tile_left(block_x == 0),
        .chroma(block_plane != 0), .dc_sign_context(sign_context), .txb_skip_context(skip_context),
        .pixel_valid, .pixel_ready, .samples, .dc_qindex(saved_dc_qindex), .ac_qindex(saved_ac_qindex),
        .frequency_count(saved_frequency_count), .recon_valid, .recon_ready, .recon_x, .recon_y, .recon_pixels, .recon_last,
        .summary_valid(coeff_summary_valid), .summary_ready(summary_ready && state_retire_ready && !tile_error),
        .summary_nonzero, .summary_dc, .out_valid, .out_ready, .out_byte, .out_last, .tile_length, .tile_error(coeff_error)
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            context_requested <= 0;
        end else if (context_fire) begin
            context_requested <= 0;
            saved_dc_qindex <= dc_qindex;
            saved_ac_qindex <= ac_qindex;
            saved_frequency_count <= frequency_count;
        end else if (request_context && state_block_ready) begin
            context_requested <= 1;
        end
    end
endmodule
