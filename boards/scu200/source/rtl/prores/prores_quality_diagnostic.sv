`timescale 1ns/1ps

// Native compressed-input smoke for the sample-preserving ProRes frontend.
// Each picture returns the counters and position-weighted sums of its I420
// words. The weights depend on coordinates so plane arbitration may reorder
// words without changing the report.
module prores_quality_diagnostic (
    input logic clk, reset,
    input logic in_valid, in_last,
    input logic [287:0] in_data,
    output logic in_ready,
    output logic byte_valid,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, keyframe, stream_error
);
    typedef enum logic [1:0] { INGEST, REPORT } state_t;
    state_t state;
    logic front_ready, pixel_valid, frame_valid, frame_ready, frame_error;
    logic [1:0] pixel_plane, sample_plane;
    logic [10:0] pixel_x, pixel_y;
    logic [31:0] pixel_data, sample_word, weighted_word;
    logic sample_pending, running, report_error;
    logic [31:0] cycles;
    logic [31:0] sample_count [3], sample_sum [3], position_sum [3];
    logic [5:0] report_index;

    prores_quality_frontend frontend (
        .clk, .reset, .in_valid(in_valid && state == INGEST), .in_last, .in_data,
        .in_ready(front_ready), .pixel_valid, .pixel_ready(state == INGEST),
        .pixel_plane, .pixel_x, .pixel_y, .pixel_data,
        .frame_valid, .frame_ready, .frame_error
    );

    assign in_ready = !reset && state == INGEST && front_ready;
    assign frame_ready = state == INGEST && !sample_pending;
    assign byte_valid = !reset && state == REPORT;
    assign byte_last = byte_valid && report_index == 6'd47;
    assign keyframe = 1;
    assign stream_error = 0;

    wire [383:0] report_data = {
        position_sum[2], sample_sum[2], sample_count[2],
        position_sum[1], sample_sum[1], sample_count[1],
        position_sum[0], sample_sum[0], sample_count[0],
        cycles, 31'b0, report_error, 32'h31445150
    };
    assign byte_data = report_data[8*report_index+:8];

    always_ff @(posedge clk) begin
        if (reset || (byte_last && byte_ready)) begin
            state <= INGEST;
            running <= 0;
            sample_pending <= 0;
            cycles <= 0;
            report_index <= 0;
            for (int p = 0; p < 3; p++) begin
                sample_count[p] <= 0;
                sample_sum[p] <= 0;
                position_sum[p] <= 0;
            end
        end else if (state == INGEST) begin
            if (in_valid && in_ready) running <= 1;
            if (running) cycles <= cycles + 1'b1;
            sample_pending <= pixel_valid;
            if (pixel_valid) begin
                sample_plane <= pixel_plane;
                sample_word <= pixel_data;
                weighted_word <= pixel_data * {pixel_y,pixel_x,1'b1};
            end
            if (sample_pending) begin
                sample_count[sample_plane] <= sample_count[sample_plane] + 1'b1;
                sample_sum[sample_plane] <= sample_sum[sample_plane] + sample_word;
                position_sum[sample_plane] <= position_sum[sample_plane] + weighted_word;
            end
            if (frame_valid && frame_ready) begin
                report_error <= frame_error;
                state <= REPORT;
            end
        end else if (byte_ready) begin
            report_index <= report_index + 1'b1;
        end
    end
endmodule
