// Seed the verified post-QP state once, then run luma, chroma, and a live terminate bin.
module original_i8_macroblock_tb (
    input logic clk, rst,
    input logic start_valid,
    output logic start_ready,
    input logic [8:0] seed_range, seed_offset,
    input logic signed [6:0] slice_qpy,
    input logic [5:0] mb_qpy, cb_qp, cr_qp,
    input logic [3:0] coded_pattern,
    input logic [1:0] chroma_pattern,
    input logic [15:0] modes,
    input logic [511:0] weights,
    input logic [127:0] cb_weights, cr_weights,
    input logic bit_valid, bit_data,
    output logic bit_ready,
    output logic [8:0] cod_range, cod_offset,
    input logic accept_coefficients,
    output logic coefficient_valid, coefficient_ready, coefficient_coded, coefficient_error,
    output logic [3:0] coefficient_index,
    output logic [63:0] significance,
    output logic [1023:0] levels,
    output logic pixels_valid,
    input logic pixels_ready,
    output logic [3:0] pixel_index,
    output logic [511:0] pixels,
    output logic pixels_last, pixels_error,
    output logic terminate_valid, terminate_error, end_of_slice
);
    typedef enum logic [1:0] {RESIDUAL, TERM_REQ, TERM_RSP, DONE} phase_t;
    phase_t phase;
    logic seed_ready, entropy_ready, luma_ready, chroma_ready, start;
    logic luma_in_ready, chroma_in_ready, luma_coeff, luma_done;
    logic luma_valid, luma_error, luma_last, chroma_valid, chroma_error, chroma_last;
    logic [1:0] luma_index;
    logic [2:0] chroma_index;
    logic [511:0] luma_pixels;
    logic [127:0] chroma_pixels;
    logic request_valid, request_ready, response_valid, response_ready, value, error;
    logic block_request, block_response, block_last;
    logic [8:0] request_context;
    logic [1:0] request_mode;

    assign start_ready = seed_ready && entropy_ready && luma_ready && chroma_ready;
    assign start = start_valid && start_ready;
    assign luma_coeff = coefficient_index < 4;
    assign coefficient_ready = accept_coefficients && (luma_coeff ? luma_in_ready : chroma_in_ready);
    assign pixels_valid = luma_done ? chroma_valid : luma_valid;
    assign pixels_error = luma_done ? chroma_error : luma_error;
    assign pixels_last = pixels_error || (luma_done && chroma_last);
    assign pixel_index = luma_done ? 4'd4 + {1'b0, chroma_index} : {2'b0, luma_index};
    assign pixels = luma_done ? {384'd0, chroma_pixels} : luma_pixels;
    assign terminate_valid = phase == DONE;
    assign request_valid = phase == TERM_REQ || (phase == RESIDUAL && block_request);
    assign response_ready = phase == TERM_RSP || (phase == RESIDUAL && block_response);

    always_ff @(posedge clk) begin
        if (rst || start) begin
            phase <= RESIDUAL;
            luma_done <= 0;
            terminate_error <= 0;
            end_of_slice <= 0;
        end else begin
            if (!luma_done && luma_valid && pixels_ready && luma_last) luma_done <= 1;
            case (phase)
                RESIDUAL: if (coefficient_valid && coefficient_ready && block_last) phase <= TERM_REQ;
                TERM_REQ: if (request_ready) phase <= TERM_RSP;
                TERM_RSP: if (response_valid) begin
                    end_of_slice <= value;
                    terminate_error <= error;
                    phase <= DONE;
                end
                default: phase <= DONE;
            endcase
        end
    end

    original_cabac_seed_backend arithmetic (
        .clk, .rst, .seed_valid(start), .seed_ready, .seed_range, .seed_offset, .slice_qpy,
        .bit_valid, .bit_data, .bit_ready, .cod_range, .cod_offset, .request_valid, .request_ready,
        .request_context(phase == TERM_REQ ? 9'd0 : request_context),
        .request_mode(phase == TERM_REQ ? 2'd2 : request_mode),
        .response_valid, .response_ready, .response_bin(value), .error
    );
    avc_cabac_i8_macroblock420 entropy (
        .clk, .rst, .start_valid(start), .start_ready(entropy_ready),
        .luma_pattern(coded_pattern), .chroma_pattern,
        .left_available(1'b0), .left_pcm(1'b0), .top_available(1'b0), .top_pcm(1'b0),
        .left_chroma_dc_coded('0), .top_chroma_dc_coded('0), .left_chroma_ac_coded('0), .top_chroma_ac_coded('0),
        .bin_req_valid(block_request), .bin_req_ready(phase == RESIDUAL && request_ready), .bin_req_mode(request_mode),
        .bin_req_context(request_context), .bin_rsp_valid(phase == RESIDUAL && response_valid),
        .bin_rsp_ready(block_response), .bin_rsp_value(value), .bin_rsp_error(error),
        .block_valid(coefficient_valid), .block_ready(coefficient_ready), .block_index(coefficient_index),
        .block_coded(coefficient_coded), .block_significant(significance), .block_levels(levels), .block_last,
        .block_error(coefficient_error)
    );
    avc_uhd_intra8_slice_luma luma (
        .clk, .reset(rst), .start_valid(start), .start_ready(luma_ready), .qp(mb_qpy), .weights, .modes,
        .residual_valid(coefficient_valid && accept_coefficients && luma_coeff), .residual_ready(luma_in_ready),
        .residual_error(coefficient_error), .residual_levels(levels),
        .out_valid(luma_valid), .out_ready(pixels_ready && !luma_done), .out_index(luma_index),
        .pixels(luma_pixels), .out_last(luma_last), .out_error(luma_error)
    );
    avc_uhd_i16_chroma_reconstruct chroma (
        .clk, .reset(rst), .start_valid(start), .start_ready(chroma_ready), .cb_qp, .cr_qp, .cb_weights, .cr_weights,
        .in_valid(coefficient_valid && accept_coefficients && !luma_coeff), .in_ready(chroma_in_ready),
        .in_error(coefficient_error), .in_levels(levels[255:0]), .prediction({16{8'd128}}),
        .out_valid(chroma_valid), .out_ready(pixels_ready && luma_done), .out_index(chroma_index),
        .pixels(chroma_pixels), .out_last(chroma_last), .out_error(chroma_error)
    );
endmodule
