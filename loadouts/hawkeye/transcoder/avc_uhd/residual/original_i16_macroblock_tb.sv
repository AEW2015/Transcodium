// Test-only join from post-QP CABAC state to the complete 4:2:0 macroblock pixels.
module original_i16_macroblock_tb (
    input  logic clk, rst,
    input  logic start_valid,
    output logic start_ready,
    input  logic [8:0] seed_range, seed_offset,
    input  logic signed [6:0] slice_qpy,
    input  logic [1:0] coded_pattern,
    input  logic [5:0] mb_qpy, cb_qp, cr_qp,
    input  logic [127:0] weights, cb_weights, cr_weights,
    input  logic bit_valid, bit_data,
    output logic bit_ready,
    output logic [8:0] cod_range, cod_offset,
    input  logic accept_coefficients,
    output logic coefficient_valid, coefficient_ready, coefficient_error, coefficient_coded,
    output logic [4:0] coefficient_index,
    output logic [15:0] significance,
    output logic [255:0] ac_levels,
    output logic pixels_valid, pixels_last, pixels_error,
    input  logic pixels_ready,
    output logic [4:0] pixel_index,
    output logic [127:0] pixels
);
    logic seed_ready, entropy_ready, luma_ready, chroma_ready, start;
    logic luma_dc, luma_ac, luma_ac_ready, chroma_in_ready;
    logic request_valid, request_ready, response_ready, response_valid, response_bin, error;
    logic [8:0] request_context;
    logic [1:0] request_mode;
    logic luma_valid, luma_last, luma_error, luma_complete, chroma_valid, chroma_last, chroma_error;
    logic [3:0] luma_index;
    logic [2:0] chroma_index;
    logic [127:0] luma_pixels, chroma_pixels;

    assign start_ready = seed_ready && entropy_ready && luma_ready && chroma_ready;
    assign start = start_valid && start_ready;
    assign luma_dc = coefficient_index == 0;
    assign luma_ac = coefficient_index < 5'd17;
    assign coefficient_ready = accept_coefficients && (luma_dc ? luma_ready : luma_ac ? luma_ac_ready : chroma_in_ready);
    assign {pixels_valid, pixels_error, pixels} = luma_complete ? {chroma_valid, chroma_error, chroma_pixels} :
                                                               {luma_valid, luma_error, luma_pixels};
    assign pixels_last = pixels_error || (luma_complete && chroma_last);
    assign pixel_index = luma_complete ? 5'd16 + 5'(chroma_index) : 5'(luma_index);

    always_ff @(posedge clk) begin
        if (rst || start) luma_complete <= 0;
        else if (!luma_complete && luma_valid && pixels_ready && luma_last) luma_complete <= 1;
    end

    avc_cabac_i16_macroblock420 blocks (
        .clk, .rst, .start_valid(start), .start_ready(entropy_ready), .luma_pattern(4'hf), .chroma_pattern(coded_pattern),
        .left_available(1'b0), .left_pcm(1'b0), .left_i16(1'b0), .left_luma_dc_coded(1'b0),
        .top_available(1'b0), .top_pcm(1'b0), .top_i16(1'b0), .top_luma_dc_coded(1'b0),
        .left_luma_ac_coded('0), .top_luma_ac_coded('0), .left_chroma_dc_coded('0), .top_chroma_dc_coded('0),
        .left_chroma_ac_coded('0), .top_chroma_ac_coded('0),
        .bin_req_valid(request_valid), .bin_req_ready(request_ready), .bin_req_mode(request_mode),
        .bin_req_context(request_context), .bin_rsp_valid(response_valid), .bin_rsp_ready(response_ready),
        .bin_rsp_value(response_bin), .bin_rsp_error(error),
        .block_valid(coefficient_valid), .block_ready(coefficient_ready), .block_index(coefficient_index),
        .block_coded(coefficient_coded), .block_significant(significance), .block_levels(ac_levels),
        .block_last(), .block_error(coefficient_error)
    );

    avc_uhd_i16_luma_reconstruct luma (
        .clk, .reset(rst), .start_valid(coefficient_valid && accept_coefficients && luma_dc),
        .start_ready(luma_ready), .qp(mb_qpy), .weights, .dc_levels(ac_levels),
        .ac_valid(coefficient_valid && accept_coefficients && luma_ac && !luma_dc), .ac_ready(luma_ac_ready),
        .ac_error(coefficient_error), .ac_levels(ac_levels[255:16]), .prediction({16{8'd128}}),
        .out_valid(luma_valid), .out_ready(!luma_complete && pixels_ready), .out_index(luma_index),
        .pixels(luma_pixels), .out_last(luma_last), .out_error(luma_error)
    );
    avc_uhd_i16_chroma_reconstruct chroma (
        .clk, .reset(rst), .start_valid(start), .start_ready(chroma_ready),
        .cb_qp, .cr_qp, .cb_weights, .cr_weights,
        .in_valid(coefficient_valid && accept_coefficients && !luma_ac), .in_ready(chroma_in_ready),
        .in_error(coefficient_error), .in_levels(ac_levels), .prediction({16{8'd128}}),
        .out_valid(chroma_valid), .out_ready(luma_complete && pixels_ready), .out_index(chroma_index),
        .pixels(chroma_pixels), .out_last(chroma_last), .out_error(chroma_error)
    );
    original_cabac_seed_backend seed_adapter (
        .clk, .rst, .seed_valid(start), .seed_ready, .seed_range, .seed_offset, .slice_qpy,
        .bit_valid, .bit_data, .bit_ready, .cod_range, .cod_offset,
        .request_valid, .request_ready, .request_context, .request_mode,
        .response_valid, .response_ready, .response_bin, .error
    );
endmodule
