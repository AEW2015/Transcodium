// Give the two existing I_PCM picture encoders the same coding-unit stream.
module p4v2_pcm_picture_encoder #(
    parameter bit HEVC = 1'b1,
    parameter int HEVC_HEADER_BYTES = 1,
    parameter string HEVC_HEADER = "header.hex",
    parameter string HEVC_PREFIX = "prefixes.hex"
) (
    input  logic clk, reset,
    input  logic start_valid,
    output logic start_ready,
    input  logic sample_valid,
    output logic sample_ready,
    input  logic [7:0] sample_data,
    output logic byte_valid,
    input  logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last
);
    if (HEVC) begin : hevc
        p4v2_hevc_pcm_encoder #(
            .HEADER_BYTES(HEVC_HEADER_BYTES), .HEADER_FILE(HEVC_HEADER), .PREFIX_FILE(HEVC_PREFIX)
        ) encoder (.*);
    end else begin : avc
        p4v2_avc_intra_pcm1080 encoder (
            .clk, .reset, .start_valid, .start_ready,
            .pixel_valid(sample_valid), .pixel_ready(sample_ready), .pixel_data(sample_data),
            .byte_valid, .byte_ready, .byte_data, .byte_last
        );
    end
endmodule
