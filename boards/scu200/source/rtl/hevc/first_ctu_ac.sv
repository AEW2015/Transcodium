`timescale 1ns/1ps
// One stock IDR access unit in, sparse signed coefficients of its CU prefix out.
// FIRST_ONLY=0 walks all roots of the pinned geometry and slice.
// Coefficient/TU events are speculative until the result handshake accepts them.
module hevc_first_ctu_ac #(
    parameter int WIDTH = 3840,
    parameter int HEIGHT = 2160,
    parameter bit FIRST_ONLY = 1,
    parameter int FIRST_ROOTS = 1,
    parameter bit ALLOW_ANGULAR = 0,
    parameter bit DESCRIBE_TUS = 0,
    parameter bit PRELOAD_RESIDUAL_CONTEXTS = 0,
    parameter bit PRELOAD_SYNTAX_CONTEXTS = 0,
    parameter bit PREPARE_RESIDUAL_GROUP_CONTEXTS = 0
) (
    input logic clk, reset, in_valid, in_last,
    output logic in_ready,
    input logic [7:0] in_data,
    output logic coeff_valid,
    input logic coeff_ready,
    output logic [1:0] coeff_component,
    output logic [2:0] coeff_log2_size,
    output logic [4:0] coeff_x, coeff_y,
    output logic signed [15:0] coeff_level,
    output logic coeff_tu_done,
    output logic tu_valid, tu_coded,
    input logic tu_ready,
    output logic [1:0] tu_component,
    output logic [2:0] tu_log2_size,
    output logic [12:0] tu_x, tu_y,
    output logic [5:0] tu_mode,
    output logic leaf_valid, leaf_split, leaf_dc_prediction,
    output logic [5:0] leaf_luma_mode, leaf_chroma_mode,
    input logic leaf_ready,
    output logic [1:0] ctu_index, leaf_index,
    output logic [15:0] ctu_column, ctu_row,
    output logic [12:0] cu_x, cu_y,
    output logic [5:0] slice_qp,
    output logic result_valid, result_supported, malformed,
    input logic result_ready,
    output logic vcl_start, idr_start, au_end
);
    logic nalu_valid, nalu_ready, nalu_first, nalu_last, nalu_au_last, framing_error, syntax_error;
    logic [7:0] nalu_data;
    logic [5:0] kind;
    logic parameter_nalu, idr_nalu, parameter_ready, parser_ready, sps_ok, pps_ok, syntax_supported;
    logic syntax_coeff_valid, syntax_tu_done, syntax_leaf_valid, syntax_tu_valid;
    logic contract_ok;

    hevc_annex_b annex_b (
        .clk, .reset, .in_valid, .in_ready, .in_data, .in_last,
        .out_valid(nalu_valid), .out_ready(nalu_ready), .out_data(nalu_data), .out_nal_type(kind),
        .out_first(nalu_first), .out_last(nalu_last), .out_au_last(nalu_au_last), .malformed(framing_error)
    );
    assign parameter_nalu = kind == 33 || kind == 34;
    assign idr_nalu = kind == 19 || kind == 20;
    assign nalu_ready = parameter_nalu ? parameter_ready : idr_nalu ? parser_ready : 1'b1;
    assign vcl_start = nalu_valid && nalu_ready && nalu_first && kind < 32;
    assign idr_start = vcl_start && idr_nalu;
    assign au_end = nalu_valid && nalu_ready && nalu_au_last;

    hevc_parameter_guard #(.WIDTH(WIDTH), .HEIGHT(HEIGHT)) parameter_guard (
        .clk, .reset, .in_valid(nalu_valid && parameter_nalu), .in_ready(parameter_ready),
        .in_data(nalu_data), .in_nal_type(kind), .in_first(nalu_first), .in_last(nalu_last),
        .sps_supported(sps_ok), .pps_supported(pps_ok)
    );
    hevc_unsplit32_syntax #(.ALLOW_MIXED(1), .FIRST_CTU_AC(1), .AC_FIRST_ONLY(FIRST_ONLY),
                          .FIRST_ROOTS(FIRST_ROOTS), .ALLOW_ANGULAR(ALLOW_ANGULAR),
                          .ROOT_COLUMNS(WIDTH/32), .ROOT_ROWS((HEIGHT+31)/32),
                          .ROOT_BOTTOM_HALF(HEIGHT%32 == 16),
                          .DESCRIBE_TUS(DESCRIBE_TUS),
                          .PRELOAD_RESIDUAL_CONTEXTS(PRELOAD_RESIDUAL_CONTEXTS),
                          .PRELOAD_SYNTAX_CONTEXTS(PRELOAD_SYNTAX_CONTEXTS),
                          .PREPARE_RESIDUAL_GROUP_CONTEXTS(PREPARE_RESIDUAL_GROUP_CONTEXTS)) syntax (
        .clk, .reset, .in_valid(nalu_valid && idr_nalu), .in_first(nalu_first), .in_last(nalu_last),
        .in_ready(parser_ready), .in_data(nalu_data), .cu_valid(syntax_leaf_valid),
        .cu_ready(!contract_ok || leaf_ready), .cu_index(ctu_index), .cu_split(leaf_split), .leaf_index,
        .ctu_column, .ctu_row, .cu_x, .cu_y,
        .cu_dc_prediction(leaf_dc_prediction), .cu_luma_mode(leaf_luma_mode), .cu_chroma_mode(leaf_chroma_mode),
        .cu_dc_level(), .cu_cb_dc(), .cu_cr_dc(), .slice_qp,
        .coeff_valid(syntax_coeff_valid), .coeff_ready(!contract_ok || coeff_ready),
        .coeff_component, .coeff_log2_size, .coeff_x, .coeff_y, .coeff_level,
        .coeff_tu_done(syntax_tu_done),
        .tu_valid(syntax_tu_valid), .tu_ready(!contract_ok || tu_ready), .tu_coded,
        .tu_component, .tu_log2_size, .tu_x, .tu_y, .tu_mode,
        .result_valid, .result_supported(syntax_supported), .result_ready, .malformed(syntax_error)
    );
    assign contract_ok = sps_ok && pps_ok;
    assign coeff_valid = contract_ok && syntax_coeff_valid;
    assign coeff_tu_done = contract_ok && syntax_tu_done;
    assign tu_valid = contract_ok && syntax_tu_valid;
    assign leaf_valid = contract_ok && syntax_leaf_valid;
    assign result_supported = contract_ok && syntax_supported;
    assign malformed = framing_error || syntax_error;
endmodule
