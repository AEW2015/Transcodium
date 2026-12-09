module luma8_sign_first_tb (
    input logic clk, rst, turnover_enabled,
    input logic start_valid,
    output logic start_ready,
    input logic [3:0] coded_pattern,
    output logic bin_req_valid,
    input logic bin_req_ready,
    output logic [1:0] bin_req_mode,
    output logic [8:0] bin_req_context,
    input logic bin_rsp_valid,
    output logic bin_rsp_ready,
    input logic bin_rsp_value, bin_rsp_error,
    output logic block_valid,
    input logic block_ready,
    output logic [1:0] block_index,
    output logic block_coded,
    output logic [63:0] block_significant,
    output logic [1023:0] block_levels,
    output logic block_last, block_error
);
    typedef struct packed {
        logic start_ready, bin_req_valid;
        logic [1:0] bin_req_mode;
        logic [8:0] bin_req_context;
        logic bin_rsp_ready, block_valid;
        logic [1:0] block_index;
        logic block_coded;
        logic [63:0] block_significant;
        logic [1023:0] block_levels;
        logic block_last, block_error;
    } output_t;
    output_t baseline, candidate, selected;
    assign selected = turnover_enabled ? candidate : baseline;
    assign {start_ready, bin_req_valid, bin_req_mode, bin_req_context, bin_rsp_ready, block_valid, block_index,
            block_coded, block_significant, block_levels, block_last, block_error} = selected;

    avc_cabac_luma8_residual_control control (
        .clk, .rst, .start_valid(start_valid && !turnover_enabled), .start_ready(baseline.start_ready),
        .coded_pattern, .bin_req_valid(baseline.bin_req_valid), .bin_req_ready(bin_req_ready && !turnover_enabled),
        .bin_req_mode(baseline.bin_req_mode), .bin_req_context(baseline.bin_req_context),
        .bin_rsp_valid(bin_rsp_valid && !turnover_enabled), .bin_rsp_ready(baseline.bin_rsp_ready),
        .bin_rsp_value, .bin_rsp_error, .block_valid(baseline.block_valid), .block_ready(block_ready && !turnover_enabled),
        .block_index(baseline.block_index), .block_coded(baseline.block_coded), .block_significant(baseline.block_significant),
        .block_levels(baseline.block_levels), .block_last(baseline.block_last), .block_error(baseline.block_error)
    );
    avc_cabac_luma8_residual staged (
        .clk, .rst, .start_valid(start_valid && turnover_enabled), .start_ready(candidate.start_ready),
        .coded_pattern, .bin_req_valid(candidate.bin_req_valid), .bin_req_ready(bin_req_ready && turnover_enabled),
        .bin_req_mode(candidate.bin_req_mode), .bin_req_context(candidate.bin_req_context),
        .bin_rsp_valid(bin_rsp_valid && turnover_enabled), .bin_rsp_ready(candidate.bin_rsp_ready),
        .bin_rsp_value, .bin_rsp_error, .block_valid(candidate.block_valid), .block_ready(block_ready && turnover_enabled),
        .block_index(candidate.block_index), .block_coded(candidate.block_coded), .block_significant(candidate.block_significant),
        .block_levels(candidate.block_levels), .block_last(candidate.block_last), .block_error(candidate.block_error)
    );
endmodule
