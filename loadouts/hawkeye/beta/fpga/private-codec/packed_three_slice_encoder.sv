// Private independent three-slice intra encoder, 25/24/19 CTU-row cuts.
// The caller owns the picture tag, and must admit start only after the word
// writer and its physical slot are idle. Abort requires coordinated reader
// cancellation and writer drain; this wrapper only discards private state.
module packed_three_slice_encoder #(
    parameter int LEADING_WORD_DEPTH = 8,
    parameter int MIDDLE_WORD_DEPTH = 32768,
    parameter int TRAILING_WORD_DEPTH = 16384,
    parameter string HEADER0 = "header0.hex",
    parameter string HEADER1 = "header1.hex",
    parameter string HEADER2 = "header2.hex"
) (
    input logic clk, rst,
    input logic start_valid, output logic start_ready,
    input logic abort,
    input logic [2:0] sample_valid, output logic [2:0] sample_ready,
    input logic [2:0][31:0] sample_data,
    output logic word_valid, input logic word_ready,
    output logic [31:0] word_data, output logic [2:0] word_count,
    output logic word_last,
    output logic picture_done, output logic active, output logic fault
);
    logic [2:0] enc_start_ready, enc_sample_ready;
    logic [2:0] byte_valid, byte_ready, byte_last;
    logic [2:0][7:0] byte_data;
    logic stage_ready, start;

    assign start_ready = !rst && !abort && stage_ready && (&enc_start_ready);
    assign start = start_valid && start_ready;
    for (genvar lane=0; lane<3; lane++) begin : encoders
        localparam int HEIGHT = lane==0 ? 25 : lane==1 ? 24 : 19;
        localparam int HEADER_BYTES = lane==0 ? 93 : 10;
        localparam string HEADER_FILE = lane==0 ? HEADER0 : lane==1 ? HEADER1 : HEADER2;
        assign sample_ready[lane] = active && !abort && enc_sample_ready[lane];
        p4v2_hevc_intra_residual_encoder #(
            .CTUS_WIDE(120), .CTUS_HIGH(HEIGHT), .QP(24),
            .SAMPLE_BYTES(4), .HEADER_BYTES(HEADER_BYTES), .HEADER_FILE(HEADER_FILE)
        ) encoder (
            .clk, .reset(rst || abort), .start_valid(start), .start_ready(enc_start_ready[lane]),
            .sample_valid(sample_valid[lane] && active && !abort),
            .sample_ready(enc_sample_ready[lane]), .sample_data(sample_data[lane]),
            .byte_valid(byte_valid[lane]), .byte_ready(byte_ready[lane]),
            .byte_data(byte_data[lane]), .byte_last(byte_last[lane])
        );
    end
    packed_nal_staging #(
        .LEADING_WORD_DEPTH(LEADING_WORD_DEPTH), .MIDDLE_WORD_DEPTH(MIDDLE_WORD_DEPTH),
        .TRAILING_WORD_DEPTH(TRAILING_WORD_DEPTH)
    ) staging (
        .clk, .rst, .start_valid(start), .start_ready(stage_ready), .abort,
        .in_valid(byte_valid), .in_ready(byte_ready), .in_byte(byte_data), .in_last(byte_last),
        .out_valid(word_valid), .out_ready(word_ready), .out_data(word_data),
        .out_count(word_count), .out_last(word_last), .picture_done, .active, .fault
    );
endmodule
