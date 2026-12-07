// SPDX-License-Identifier: 0BSD

// Native 1080p passthrough of I_PCM samples in macroblock order. A failed
// AVC picture can leave an incomplete HEVC prefix or payload on the stream.
// The receiver discards it on error. A valid HEVC end requires the AVC tail.
module avc_hevc_pcm (
    input logic clk, reset,
    input logic in_valid, in_last,
    input logic [7:0] in_data,
    output logic in_ready,
    input logic out_ready,
    output logic out_valid, out_last, error,
    output logic [7:0] out_data
);
    logic sample_valid, sample_ready, picture_done;
    logic raw_valid, raw_last;
    logic [7:0] sample_data;

    assign out_valid = raw_valid && !error;
    assign out_last = raw_last && !error;

    avc_pcm_decode decode (
        .clk, .reset, .in_valid, .in_last, .in_data, .in_ready,
        .out_ready(sample_ready), .out_valid(sample_valid), .picture_done, .error,
        .out_data(sample_data)
    );

    hevc_pcm_encode encode (
        .clk, .reset, .in_valid(sample_valid), .picture_commit(picture_done),
        .in_data(sample_data), .in_ready(sample_ready), .out_ready(out_ready && !error),
        .out_valid(raw_valid), .out_last(raw_last), .out_data
    );
endmodule
