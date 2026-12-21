// One square block from tile-local DC prediction through coefficient syntax events.
module av1_dc_entropy_block #(
    parameter int SIZE = 32
) (
    input  logic clk, rst,
    input  logic border_valid,
    output logic border_ready,
    input  logic [8*SIZE-1:0] top_border, left_border,
    input  logic top_available, left_available, tile_top, tile_left,
    input  logic chroma,
    input  logic [1:0] dc_sign_context,
    input  logic [3:0] txb_skip_context,
    input  logic pixel_valid,
    output logic pixel_ready,
    input  logic [31:0] samples,
    input  logic [7:0] dc_qindex, ac_qindex,
    input  logic [5:0] frequency_count,
    output logic block_active,
    output logic [7:0] prediction_dc,
    output logic recon_valid,
    input  logic recon_ready,
    output logic [4:0] recon_x, recon_y,
    output logic [31:0] recon_pixels,
    output logic recon_last,
    output logic [3:0] accepted_nonzero,
    output logic symbol_valid,
    input  logic symbol_ready,
    output logic [2:0] symbol_kind,
    output logic [4:0] symbol_context,
    output logic [3:0] symbol_value, symbol_alphabet,
    output logic symbol_chroma,
    output logic done_valid,
    input  logic done_ready,
    output logic done_error,
    output logic done_nonzero,
    output logic signed [20:0] done_dc
);
    logic pending, recon_finished, entropy_finished, skip_sent;
    logic scan_border_ready, saved_chroma;
    logic [1:0] saved_dc_sign_context;
    logic [3:0] saved_skip_context;
    logic block_valid, block_ready, block_error, coeff_valid, coeff_ready, coeff_last;
    logic [10:0] block_eob;
    logic [9:0] coeff_index;
    logic [4:0] coeff_x, coeff_y;
    logic signed [20:0] coeff_level;
    logic recon_retire, entropy_retire, skip_valid, good_header, header_forward, entropy_header_ready;
    logic event_valid, event_chroma;
    logic [2:0] event_kind;
    logic [4:0] event_context;
    logic [3:0] event_value, event_alphabet;

    assign border_ready = !rst && !pending && scan_border_ready;
    assign recon_retire = recon_valid && recon_ready && recon_last;
    assign entropy_retire = done_valid && done_ready;
    assign good_header = !block_error && saved_skip_context <= 12 && saved_dc_sign_context != 3;
    assign skip_valid = block_valid && good_header && !skip_sent;
    assign header_forward = block_valid && (!good_header || skip_sent);
    assign block_ready = header_forward && entropy_header_ready;
    assign symbol_valid = skip_valid || event_valid;
    assign symbol_kind = skip_valid ? 3'd7 : event_kind;
    assign symbol_context = skip_valid ? {1'b0, saved_skip_context} : event_context;
    assign symbol_value = skip_valid ? {3'b0, (block_eob == 0)} : event_value;
    assign symbol_alphabet = skip_valid ? 4'd2 : event_alphabet;
    assign symbol_chroma = skip_valid ? saved_chroma : event_chroma;

    av1_dc_scanned_block #(.SIZE(SIZE)) scanned (
        .clk, .rst, .border_valid(border_valid && !pending), .border_ready(scan_border_ready),
        .top_border, .left_border, .top_available, .left_available, .tile_top, .tile_left,
        .pixel_valid, .pixel_ready, .samples, .dc_qindex, .ac_qindex, .frequency_count,
        .block_active, .prediction_dc, .recon_valid, .recon_ready, .recon_x, .recon_y,
        .recon_pixels, .recon_last, .accepted_nonzero, .block_valid, .block_ready, .block_eob, .block_error,
        .coeff_valid, .coeff_ready, .coeff_level, .coeff_index, .coeff_x, .coeff_y, .coeff_last
    );

    av1_coeff_events #(.SIZE(SIZE)) entropy (
        .clk, .rst, .block_valid(header_forward), .block_ready(entropy_header_ready), .block_eob, .block_error(!good_header),
        .block_chroma(saved_chroma), .block_dc_sign_context(saved_dc_sign_context),
        .coeff_valid, .coeff_ready, .coeff_level, .coeff_index, .coeff_x, .coeff_y, .coeff_last,
        .symbol_valid(event_valid), .symbol_ready(symbol_ready && !skip_valid), .symbol_kind(event_kind),
        .symbol_context(event_context), .symbol_value(event_value), .symbol_alphabet(event_alphabet),
        .symbol_chroma(event_chroma), .done_valid, .done_ready, .done_error
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            pending <= 0;
            recon_finished <= 0;
            entropy_finished <= 0;
            skip_sent <= 0;
            done_nonzero <= 0;
            done_dc <= 0;
        end else if (border_valid && border_ready) begin
            pending <= 1;
            recon_finished <= 0;
            entropy_finished <= 0;
            saved_chroma <= chroma;
            saved_dc_sign_context <= dc_sign_context;
            saved_skip_context <= txb_skip_context;
            skip_sent <= 0;
            done_nonzero <= 0;
            done_dc <= 0;
        end else if ((recon_finished || recon_retire) && (entropy_finished || entropy_retire)) begin
            pending <= 0;
            recon_finished <= 0;
            entropy_finished <= 0;
        end else begin
            if (skip_valid && symbol_ready) skip_sent <= 1;
            if (block_valid && block_ready) done_nonzero <= good_header && block_eob != 0;
            if (coeff_valid && coeff_ready && coeff_index == 0) done_dc <= coeff_level;
            if (recon_retire) recon_finished <= 1;
            if (entropy_retire) entropy_finished <= 1;
        end
    end
endmodule
