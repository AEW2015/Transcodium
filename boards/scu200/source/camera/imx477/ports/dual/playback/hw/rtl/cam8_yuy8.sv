`timescale 1ns/1ps
// One queued LPDDR5 read carries a complete 1920x1080 YUYV picture.
// Never advance the camera counters on a stall. A slow upload stretches
// the interval instead of repeating a picture or skipping a slot.
module cam8_yuy8 (
    input logic clk, reset, in_valid, in_last,
    input logic [287:0] in_data,
    output logic in_ready,
    output logic byte_valid, byte_last, keyframe,
    output logic [67:0] byte_data,
    input logic byte_ready,
    output logic stream_error
);
    localparam int PERIOD = 187500000/30;
    logic [22:0] cooldown;
    logic [63:0] ticks, source_capture_ticks, source_frame_id;
    logic [255:0] words;
    logic [16:0] beat;
    logic [10:0] row;
    logic [9:0] pair_x;
    logic [8:0] gap;
    logic [2:0] fraction;
    logic have, draining, malformed;
    wire capture_open, error, full, empty, wr_busy, rd_busy;
    wire pixel_ready, pixel_valid, source_ready, source_valid, source_good;
    wire [1:0] pixel_plane;
    wire [10:0] pixel_x, pixel_y;
    wire [31:0] pixel_data;
    wire word_ready, word_sof, word_eol;
    wire [31:0] word_data;
    wire final_beat = beat == 17'd129599;
    wire retired = byte_valid && byte_ready && byte_last;
    assign stream_error = error || malformed;
    assign in_ready = !reset && !stream_error && !have && !draining &&
                      (beat != 0 || (cooldown == 0 && capture_open));
    wire accept = in_valid && in_ready;
    wire push = !reset && have && gap == 0 && !full && !wr_busy && !stream_error;
    wire valid = !reset && !empty && !rd_busy;

    always_ff @(posedge clk) begin
        if (reset) begin
            ticks <= 0;
            source_frame_id <= 0;
            source_capture_ticks <= 0;
            cooldown <= 0;
            malformed <= 0;
            have <= 0;
            draining <= 0;
            beat <= 0;
            row <= 0;
            pair_x <= 0;
            fraction <= 0;
            gap <= 0;
        end else begin
            ticks <= ticks + 1'b1;
            if (cooldown != 0) cooldown <= cooldown - 1'b1;
            if (gap != 0) gap <= gap - 1'b1;
            if (retired) draining <= 0;
            if (accept) begin
                if (in_data[287:256] != '1 || in_last != final_beat) malformed <= 1;
                else begin
                    words <= in_data[255:0];
                    have <= 1;
                    beat <= final_beat ? 0 : beat + 1'b1;
                    draining <= final_beat;
                    if (beat == 0) begin
                        source_frame_id <= source_frame_id + 1'b1;
                        source_capture_ticks <= ticks;
                        cooldown <= 23'(PERIOD-1);
                    end
                end
            end
            // Match the camera active-line spacing. The next DDR beat can
            // refill the shift register during the gap after lane seven.
            if (push) begin
                words <= words >> 32;
                if (&pair_x[2:0]) have <= 0;
                if (pair_x == 959) begin
                    pair_x <= 0;
                    if (row == 1079) begin
                        row <= 0;
                        fraction <= 0;
                        gap <= 0;
                    end else begin
                        row <= row + 1'b1;
                        fraction <= fraction >= 3 ? fraction - 3'd3 : fraction + 3'd4;
                        gap <= fraction == 3 ? 9'd281 : 9'd280;
                    end
                end else begin
                    pair_x <= pair_x + 1'b1;
                    gap <= (fraction[2] ^ pair_x[0]) ? 9'd2 : 9'd1;
                end
            end
        end
    end
    xpm_fifo_sync #(
        .FIFO_MEMORY_TYPE("block"), .FIFO_WRITE_DEPTH(4096),
        .WRITE_DATA_WIDTH(34), .READ_DATA_WIDTH(34),
        .READ_MODE("fwft"), .FIFO_READ_LATENCY(0), .USE_ADV_FEATURES("0000")
    ) input_words (
        .wr_clk(clk), .rst(reset), .wr_en(push),
        .din({row == 0 && pair_x == 0, pair_x == 959, words[31:0]}),
        .full, .wr_rst_busy(wr_busy),
        .rd_en(valid && word_ready), .empty, .rd_rst_busy(rd_busy),
        .dout({word_sof,word_eol,word_data}), .sleep(1'b0),
        .injectsbiterr(1'b0), .injectdbiterr(1'b0)
    );
    imx477_av1_source source (
        .in_valid(valid), .in_ready(word_ready), .in_data(word_data),
        .in_sof(word_sof), .in_eol(word_eol), .in_fault(malformed), .*
    );
    stream_pair pair (.pattern(1'b0), .byte_key(keyframe), .*);
endmodule
