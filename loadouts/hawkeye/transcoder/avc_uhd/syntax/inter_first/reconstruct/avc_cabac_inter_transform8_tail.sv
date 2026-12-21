// First slice macroblock after MVD. The reference index is implied.
module avc_cabac_inter_transform8_tail (
    input logic clk, rst,
    input logic start_valid,
    output logic start_ready,
    input logic [5:0] slice_qp,
    input logic transform_allowed,

    output logic bin_req_valid,
    input logic bin_req_ready,
    output logic [1:0] bin_req_mode,
    output logic [8:0] bin_req_context,
    input logic bin_rsp_valid,
    output logic bin_rsp_ready,
    input logic bin_rsp_value, bin_rsp_error,

    output logic header_valid,
    input logic header_ready,
    output logic [3:0] luma_pattern,
    output logic [1:0] chroma_pattern,
    output logic transform_8x8,
    output logic [5:0] qp,
    output logic signed [6:0] qp_delta,

    output logic block_valid,
    input logic block_ready,
    output logic [3:0] block_index,
    output logic block_coded,
    output logic [63:0] block_significant,
    output logic [1023:0] block_levels,
    output logic block_last,

    output logic end_valid,
    input logic end_ready,
    output logic end_of_slice, end_error
);
    typedef enum logic [2:0] {IDLE, HEADER, RESIDUAL, END_REQUEST, END_RESPONSE, COMPLETE} phase_t;
    phase_t phase;
    logic header_in_ready, header_out_valid, header_error, header_start_residual;
    logic residual_in_ready, residual_valid, residual_last, residual_error;
    logic header_request, header_response, residual_request, residual_response;
    logic [1:0] header_mode, residual_mode;
    logic [8:0] header_context, residual_context;

    assign start_ready = !rst && phase == IDLE && header_in_ready && residual_in_ready;
    assign header_valid = phase == HEADER && header_out_valid;
    assign header_start_residual = header_valid && header_ready && !header_error && (transform_8x8 || luma_pattern == 0);
    assign block_valid = phase == RESIDUAL && residual_valid;
    assign block_last = block_valid && residual_last;
    assign end_valid = !rst && phase == COMPLETE;

    always_comb begin
        bin_req_valid = 0;
        bin_req_mode = 0;
        bin_req_context = 0;
        bin_rsp_ready = 0;
        case (phase)
            HEADER: begin
                bin_req_valid = header_request;
                bin_req_mode = header_mode;
                bin_req_context = header_context;
                bin_rsp_ready = header_response;
            end
            RESIDUAL: begin
                bin_req_valid = residual_request;
                bin_req_mode = residual_mode;
                bin_req_context = residual_context;
                bin_rsp_ready = residual_response;
            end
            END_REQUEST: begin
                bin_req_valid = 1;
                bin_req_mode = 2'd2;
            end
            END_RESPONSE: bin_rsp_ready = 1;
            default: begin end
        endcase
    end

    avc_cabac_inter_cbp_qp header (
        .clk, .rst, .in_valid(start_valid && start_ready), .in_ready(header_in_ready),
        .left_available(1'b0), .top_available(1'b0), .left_pcm(1'b0), .top_pcm(1'b0),
        .left_luma_right_edge('0), .top_luma_bottom_edge('0), .left_chroma_pattern('0), .top_chroma_pattern('0),
        .left_transform_8x8(1'b0), .top_transform_8x8(1'b0), .transform_allowed,
        .previous_qp(slice_qp), .previous_delta_nonzero(1'b0),
        .bin_req_valid(header_request), .bin_req_ready(phase == HEADER && bin_req_ready),
        .bin_req_mode(header_mode), .bin_req_context(header_context),
        .bin_rsp_valid(phase == HEADER && bin_rsp_valid), .bin_rsp_ready(header_response), .bin_rsp_value, .bin_rsp_error,
        .out_valid(header_out_valid), .out_ready(phase == HEADER && header_ready),
        .luma_pattern, .chroma_pattern, .transform_8x8, .qp, .qp_delta, .out_error(header_error)
    );

    // Unavailable inter neighbors contribute a zero coded-block condition.
    // The existing intra worker accepts effective neighbor flags via its edge inputs.
    avc_cabac_i8_macroblock420 residual (
        .clk, .rst, .start_valid(header_start_residual), .start_ready(residual_in_ready),
        .luma_pattern, .chroma_pattern, .left_available(1'b1), .left_pcm(1'b0), .top_available(1'b1), .top_pcm(1'b0),
        .left_chroma_dc_coded('0), .top_chroma_dc_coded('0), .left_chroma_ac_coded('0), .top_chroma_ac_coded('0),
        .bin_req_valid(residual_request), .bin_req_ready(phase == RESIDUAL && bin_req_ready),
        .bin_req_mode(residual_mode), .bin_req_context(residual_context),
        .bin_rsp_valid(phase == RESIDUAL && bin_rsp_valid), .bin_rsp_ready(residual_response), .bin_rsp_value, .bin_rsp_error,
        .block_valid(residual_valid), .block_ready(phase == RESIDUAL && block_ready),
        .block_index, .block_coded, .block_significant, .block_levels, .block_last(residual_last), .block_error(residual_error)
    );

    always_ff @(posedge clk) begin
        if (rst) phase <= IDLE;
        else case (phase)
            IDLE: if (start_valid && start_ready) begin
                end_of_slice <= 0;
                end_error <= 0;
                phase <= HEADER;
            end
            HEADER: if (header_valid && header_ready) begin
                end_error <= !header_start_residual;
                phase <= header_start_residual ? RESIDUAL : COMPLETE;
            end
            RESIDUAL: if (block_valid && block_ready && block_last) begin
                end_error <= residual_error;
                phase <= residual_error ? COMPLETE : END_REQUEST;
            end
            END_REQUEST: if (bin_req_ready) phase <= END_RESPONSE;
            END_RESPONSE: if (bin_rsp_valid) begin
                end_error <= bin_rsp_error;
                end_of_slice <= bin_rsp_value;
                phase <= COMPLETE;
            end
            COMPLETE: if (end_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
