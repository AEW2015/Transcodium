`timescale 1ns/1ps

// One PCIe packet carries one tightly packed coded I420 frame, including
// the crop padding captured by the camera image. Forward it without conversion.
module av1_i420_replay_ingress #(
    parameter int WIDTH = 1920,
    parameter int CODED_HEIGHT = 1088
) (
    input logic clk, reset, capture_open,
    input logic in_valid, in_last,
    input logic [287:0] in_data,
    output logic in_ready,
    output logic pixel_valid,
    input logic pixel_ready,
    output logic [1:0] pixel_plane,
    output logic [10:0] pixel_x, pixel_y,
    output logic [31:0] pixel_data,
    output logic source_valid, source_good,
    input logic source_ready,
    output logic error
);
    localparam int FRAME_BEATS = WIDTH * CODED_HEIGHT * 3 / 64;
    localparam int BEAT_COUNT_BITS = $clog2(FRAME_BEATS);
    logic [BEAT_COUNT_BITS-1:0] beat_index;
    logic [255:0] words;
    logic [2:0] word_index;
    logic full, finished, started;

    wire last_beat = beat_index == BEAT_COUNT_BITS'(FRAME_BEATS - 1);
    wire row_end = pixel_x == (pixel_plane == 0 ? 11'(WIDTH - 4) : 11'(WIDTH / 2 - 4));
    wire plane_end = pixel_y == (pixel_plane == 0 ? 11'(CODED_HEIGHT - 1) : 11'(CODED_HEIGHT / 2 - 1));
    assign in_ready = !reset && !error && !full && !finished && (started || capture_open);
    assign pixel_valid = !reset && !error && full;
    assign pixel_data = words[31:0];
    assign source_valid = !reset && finished;
    assign source_good = finished && !error;

    if (WIDTH < 64 || WIDTH > 2048 || WIDTH % 64 != 0 ||
        CODED_HEIGHT < 2 || CODED_HEIGHT > 2048 || CODED_HEIGHT % 2 != 0)
        initial $fatal(1, "Invalid I420 replay geometry");

    always_ff @(posedge clk) begin
        if (reset || (source_valid && source_ready)) begin
            beat_index <= 0;
            word_index <= 0;
            pixel_plane <= 0;
            pixel_x <= 0;
            pixel_y <= 0;
            full <= 0;
            finished <= 0;
            started <= 0;
            error <= 0;
        end else if (in_valid && in_ready) begin
            if (in_data[287:256] != 32'hffffffff || in_last != last_beat) begin
                error <= 1;
            end else begin
                words <= in_data[255:0];
                word_index <= 0;
                full <= 1;
                started <= 1;
            end
        end else if (pixel_valid && pixel_ready) begin
            words <= words >> 32;
            word_index <= word_index + 1'b1;
            if (row_end) begin
                pixel_x <= 0;
                if (plane_end) begin
                    pixel_y <= 0;
                    pixel_plane <= pixel_plane + 1'b1;
                end else pixel_y <= pixel_y + 1'b1;
            end else pixel_x <= pixel_x + 11'd4;
            if (&word_index) begin
                full <= 0;
                if (last_beat) finished <= 1;
                else beat_index <= beat_index + 1'b1;
            end
        end
    end
endmodule
