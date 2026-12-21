// Test-only 4:2:0 join seeded at the boundary after the original luma AC blocks.
module original_i16_chroma_tb (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [8:0] seed_range, seed_offset,
    input  logic signed [6:0] slice_qpy,
    input  logic [1:0] coded_pattern,
    input  logic [5:0] cb_qp, cr_qp,
    input  logic [127:0] cb_weights, cr_weights,
    input  logic bit_valid, bit_data,
    output logic bit_ready,
    output logic [8:0] cod_range, cod_offset,
    input  logic accept_coefficients,
    output logic coefficient_valid, coefficient_ready, coefficient_error, coefficient_coded,
    output logic [3:0] coefficient_index,
    output logic [14:0] significance,
    output logic [255:0] ac_levels,
    output logic pixels_valid, pixels_last, pixels_error,
    input  logic pixels_ready,
    output logic [2:0] pixel_index,
    output logic [127:0] pixels
);
    logic seed_ready, entropy_ready, recon_ready, recon_in_ready, start;
    logic request_valid, request_ready, response_ready, response_valid, response_bin, error;
    logic [8:0] request_context;
    logic [1:0] request_mode;

    assign start_ready = seed_ready && entropy_ready && recon_ready;
    assign start = start_valid && start_ready;
    assign coefficient_ready = accept_coefficients && recon_in_ready;

    avc_cabac_chroma420_residual blocks (
        .clk, .rst, .start_valid(start), .start_ready(entropy_ready), .coded_pattern,
        .left_available(1'b0), .left_pcm(1'b0), .top_available(1'b0), .top_pcm(1'b0),
        .left_dc_coded('0), .top_dc_coded('0), .left_ac_coded('0), .top_ac_coded('0),
        .bin_req_valid(request_valid), .bin_req_ready(request_ready),
        .bin_req_mode(request_mode), .bin_req_context(request_context),
        .bin_rsp_valid(response_valid), .bin_rsp_ready(response_ready),
        .bin_rsp_value(response_bin), .bin_rsp_error(error),
        .block_valid(coefficient_valid), .block_ready(coefficient_ready), .block_index(coefficient_index),
        .block_coded(coefficient_coded), .block_significant(significance), .block_levels(ac_levels),
        .block_last(), .block_error(coefficient_error)
    );

    avc_uhd_i16_chroma_reconstruct reconstruct (
        .clk, .reset(rst), .start_valid(start), .start_ready(recon_ready),
        .cb_qp, .cr_qp, .cb_weights, .cr_weights,
        .in_valid(coefficient_valid && accept_coefficients), .in_ready(recon_in_ready),
        .in_error(coefficient_error), .in_levels(ac_levels), .prediction({16{8'd128}}),
        .out_valid(pixels_valid), .out_ready(pixels_ready), .out_index(pixel_index), .pixels,
        .out_last(pixels_last), .out_error(pixels_error)
    );

    original_cabac_seed_backend seed_adapter (
        .clk, .rst, .seed_valid(start), .seed_ready, .seed_range, .seed_offset, .slice_qpy,
        .bit_valid, .bit_data, .bit_ready, .cod_range, .cod_offset,
        .request_valid, .request_ready, .request_context, .request_mode,
        .response_valid, .response_ready, .response_bin, .error
    );
endmodule
