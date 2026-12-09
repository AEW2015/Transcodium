`timescale 1ns/1ps

// Forward a word-aligned region from the 1080p I420 stream. The full-picture
// mode appends neutral samples to complete the last coded superblock row.
module prores_av1_fixed_ingress #(
    parameter int X = 864, Y = 480, WIDTH = 128, HEIGHT = 64,
    parameter int CODED_HEIGHT = HEIGHT,
    parameter bit RETIME_WORD_DECODER = 0
) (
    input logic clk, reset,
    input logic in_valid, in_last,
    input logic [287:0] in_data,
    output logic in_ready,
    input logic capture_open,
    output logic pixel_valid,
    input logic pixel_ready,
    output logic [1:0] pixel_plane,
    output logic [10:0] pixel_x, pixel_y,
    output logic [31:0] pixel_data,
    output logic source_valid, source_good,
    input logic source_ready
);
    logic live_valid, live_ready, live_frame_valid, live_frame_ready, live_error;
    logic [1:0] live_plane;
    logic [10:0] source_x, source_y;
    logic [31:0] live_data;
    wire luma = live_plane == 0;
    wire [10:0] origin_x = luma ? 11'(X) : 11'(X/2);
    wire [10:0] origin_y = luma ? 11'(Y) : 11'(Y/2);
    wire inside_crop = source_x >= origin_x && source_x < origin_x + (luma ? WIDTH : WIDTH/2) &&
                       source_y >= origin_y && source_y < origin_y + (luma ? HEIGHT : HEIGHT/2);

    if (X < 0 || X % 8 != 0 || Y < 0 || Y % 2 != 0 || X+WIDTH > 1920 || Y+HEIGHT > 1080 ||
        CODED_HEIGHT < HEIGHT || CODED_HEIGHT > 1088 || CODED_HEIGHT % 2 != 0)
        initial $fatal(1,"Invalid viewport for the scaled ProRes I420 stream");

    prores_quality_frontend #(.DECODER_LANES(2), .RETIME_WORD_DECODER(RETIME_WORD_DECODER)) frontend (
        .clk, .reset, .in_valid(in_valid && capture_open), .in_last, .in_data,
        .in_ready(live_ready), .pixel_valid(live_valid),
        .pixel_ready(capture_open && (!inside_crop || pixel_ready)), .pixel_plane(live_plane),
        .pixel_x(source_x), .pixel_y(source_y), .pixel_data(live_data),
        .frame_valid(live_frame_valid), .frame_ready(live_frame_ready), .frame_error(live_error)
    );
    assign in_ready = capture_open && live_ready;
    assign source_good = !live_error;
    assign live_frame_ready = source_ready && source_valid;

    if (CODED_HEIGHT > HEIGHT) begin : pad_picture
        logic pad_active, pad_done;
        logic [1:0] pad_plane;
        logic [10:0] pad_x, pad_y;
        wire at_row_end = pad_x == (pad_plane == 0 ? 11'(WIDTH-4) : 11'(WIDTH/2-4));
        wire at_plane_end = pad_y == (pad_plane == 0 ? 11'(CODED_HEIGHT-1) : 11'(CODED_HEIGHT/2-1));

        assign pixel_valid = pad_active || (live_valid && inside_crop);
        assign pixel_plane = pad_active ? pad_plane : live_plane;
        assign pixel_x = pad_active ? pad_x : source_x - origin_x;
        assign pixel_y = pad_active ? pad_y : source_y - origin_y;
        assign pixel_data = pad_active ? 32'h80808080 : live_data;
        assign source_valid = live_frame_valid && (live_error || pad_done);

        always_ff @(posedge clk) begin
            if (reset || live_frame_ready) begin
                pad_active <= 0;
                pad_done <= 0;
            end else if (!pad_active && !pad_done && live_frame_valid && !live_error) begin
                pad_active <= 1;
                pad_plane <= 0;
                pad_x <= 0;
                pad_y <= 11'(HEIGHT);
            end else if (pad_active && pixel_ready) begin
                if (!at_row_end) pad_x <= pad_x + 11'd4;
                else begin
                    pad_x <= 0;
                    if (!at_plane_end) pad_y <= pad_y + 1'b1;
                    else if (pad_plane == 2) begin
                        pad_active <= 0;
                        pad_done <= 1;
                    end else begin
                        pad_plane <= pad_plane + 1'b1;
                        pad_y <= 11'(HEIGHT/2);
                    end
                end
            end
        end
    end else begin : whole_blocks
        assign pixel_valid = live_valid && inside_crop;
        assign pixel_plane = live_plane;
        assign pixel_x = source_x - origin_x;
        assign pixel_y = source_y - origin_y;
        assign pixel_data = live_data;
        assign source_valid = live_frame_valid;
    end
endmodule
