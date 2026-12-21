// Category 1 progressive Intra_16x16 luma AC. Result bit k is full scan k+1.
// Supply the neighboring transform block's presence and coded status after
// the caller resolves same-slice availability and any 8x8 transform mapping.
module avc_cabac_i16_ac_map #(
    parameter int TAG_BITS = 32
) (
    input  logic                    clk, rst,
    input  logic                    in_valid,
    output logic                    in_ready,
    input  logic [TAG_BITS-1:0]     in_tag,
    input  logic                    in_coded_known, in_coded,
    input  logic                    left_available, left_pcm, left_block_present, left_block_coded,
    input  logic                    top_available, top_pcm, top_block_present, top_block_coded,

    output logic                    bin_req_valid,
    input  logic                    bin_req_ready,
    output logic [8:0]              bin_req_context,
    input  logic                    bin_rsp_valid,
    output logic                    bin_rsp_ready,
    input  logic                    bin_rsp_value, bin_rsp_error,

    output logic                    out_valid,
    input  logic                    out_ready,
    output logic [TAG_BITS-1:0]     out_tag,
    output logic                    out_error, out_coded,
    output logic [15:0]             out_significant,
    output logic [3:0]              out_last,
    output logic [4:0]              out_nonzero
);
    avc_cabac_i16_dc_map #(.TAG_BITS(TAG_BITS), .CATEGORY1_AC(1'b1)) significance (
        .clk, .rst, .in_valid, .in_ready, .in_tag, .in_coded_known, .in_coded,
        .left_available, .left_pcm, .left_i16(left_block_present), .left_dc_coded(left_block_coded),
        .top_available, .top_pcm, .top_i16(top_block_present), .top_dc_coded(top_block_coded),
        .bin_req_valid, .bin_req_ready, .bin_req_context,
        .bin_rsp_valid, .bin_rsp_ready, .bin_rsp_value, .bin_rsp_error,
        .out_valid, .out_ready, .out_tag, .out_error, .out_coded, .out_significant, .out_last, .out_nonzero
    );
endmodule
