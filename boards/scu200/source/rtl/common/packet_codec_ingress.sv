`timescale 1ns/1ps

// Publish the descriptor before streaming one access unit. An errored
// DDR read uses an empty keep mask, which aborts the unit without
// forwarding bytes. The consumer must discard/reset that unit on error.
module packet_codec_ingress (
    input logic clk, reset,
    input logic packet_valid,
    output logic packet_ready,
    input logic [31:0] packet_bytes, packet_tag,
    input logic [63:0] packet_pts,
    output logic begin_valid,
    input logic begin_ready,
    output logic [31:0] begin_bytes, begin_tag,
    output logic [63:0] begin_pts,
    input logic beat_valid,
    output logic beat_ready,
    input logic [255:0] beat_data,
    input logic [31:0] beat_keep,
    input logic beat_last,
    output logic byte_valid,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last,
    output logic unit_error
);
    logic active, serializer_ready;

    assign begin_valid = !reset && !active && packet_valid;
    assign packet_ready = !reset && !active && begin_ready;
    assign begin_bytes = packet_bytes;
    assign begin_tag = packet_tag;
    assign begin_pts = packet_pts;
    assign beat_ready = !reset && active && serializer_ready;

    packet_bytes #(.TAG_WIDTH(1)) serializer (
        .clk, .reset,
        .beat_valid(beat_valid && beat_ready && beat_keep != 0),
        .beat_ready(serializer_ready),
        .beat_data, .beat_keep, .beat_last, .beat_tag(1'b0),
        .byte_valid, .byte_ready, .byte_data, .byte_last, .byte_tag(),
        .pair_ready(1'b0), .second_valid(), .second_last(), .second_data()
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            active <= 0;
            unit_error <= 0;
        end else begin
            unit_error <= beat_valid && beat_ready && beat_keep == 0;
            if (packet_valid && packet_ready) active <= 1;
            if ((byte_valid && byte_ready && byte_last) ||
                (beat_valid && beat_ready && beat_keep == 0)) active <= 0;
        end
    end
endmodule
