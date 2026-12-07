// Give the two existing I_PCM picture encoders the same coding-unit stream.
module pcm_picture_encoder #(
    parameter bit HEVC = 1'b1,
    parameter int HEVC_HEADER_BYTES = 1,
    parameter string HEVC_HEADER = "header.hex",
    parameter string HEVC_PREFIX = "prefixes.hex",
    parameter int FRAME_UNITS = 120 * 68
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
        hevc_pcm_encoder #(
            .HEADER_BYTES(HEVC_HEADER_BYTES), .HEADER_FILE(HEVC_HEADER), .PREFIX_FILE(HEVC_PREFIX),
            .FRAME_CTUS(FRAME_UNITS)
        ) encoder (.*);
    end else begin : avc
        avc_intra_pcm1080 #(.FRAME_MBS(FRAME_UNITS)) encoder (
            .clk, .reset, .start_valid, .start_ready,
            .pixel_valid(sample_valid), .pixel_ready(sample_ready), .pixel_data(sample_data),
            .byte_valid, .byte_ready, .byte_data, .byte_last
        );
    end
endmodule
