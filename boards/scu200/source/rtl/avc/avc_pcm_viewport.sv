`timescale 1ns/1ps

// Store the existing coordinate-tagged 128x64 I420 viewport until its frame
// status is good, then present the 32 macroblocks in I_PCM sample order.
module avc_pcm_viewport (
    input logic clk, reset,
    output logic capture_open,
    input logic pixel_valid,
    output logic pixel_ready,
    input logic [1:0] pixel_plane,
    input logic [10:0] pixel_x, pixel_y,
    input logic [31:0] pixel_data,
    input logic source_valid, source_good,
    output logic source_ready,
    input logic byte_ready,
    output logic byte_valid, byte_last,
    output logic [7:0] byte_data,
    output logic frame_valid, frame_good,
    input logic frame_ready
);
    import avc_viewport_profile::*;
    localparam int Y_WORDS = 2048, CHROMA_WORDS = 512;
    localparam int PICTURE_WORDS = Y_WORDS+2*CHROMA_WORDS;
    typedef enum logic [2:0] { CAPTURE, READ_WORD, SEND_WORD, WAIT_TAIL, RESULT } state_t;
    state_t state;
    (* ram_style = "block" *) logic [31:0] raster[PICTURE_WORDS];
    logic [31:0] pcm_word;
    logic [11:0] accepted_words;
    logic malformed;
    logic [4:0] macroblock;
    logic [8:0] sample_number;
    logic sample_ready;

    wire capture_luma = pixel_plane == 0;
    wire legal_word = pixel_plane < 3 && pixel_x[1:0] == 0 &&
                      pixel_x < (capture_luma ? 11'd128 : 11'd64) &&
                      pixel_y < (capture_luma ? 11'd64 : 11'd32) && accepted_words < 12'(PICTURE_WORDS);
    wire [11:0] capture_address = capture_luma ? {1'b0,pixel_y[5:0],pixel_x[6:2]} :
        (pixel_plane == 1 ? 12'(Y_WORDS) : 12'(Y_WORDS+CHROMA_WORDS)) +
        {3'b0,pixel_y[4:0],pixel_x[5:2]};
    wire read_luma = !sample_number[8];
    wire [11:0] output_address = read_luma ?
        {1'b0,macroblock[4:3],sample_number[7:4],macroblock[2:0],sample_number[3:2]} :
        (sample_number[6] ? 12'(Y_WORDS+CHROMA_WORDS) : 12'(Y_WORDS)) +
        {3'b0,macroblock[4:3],sample_number[5:3],macroblock[2:0],sample_number[2]};

    assign capture_open = !reset && state == CAPTURE;
    assign pixel_ready = capture_open;
    assign source_ready = capture_open && !pixel_valid;
    assign frame_valid = !reset && state == RESULT;

    avc_pcm_encode #(.MACROBLOCKS(32), .PREFIX_BYTES(PREFIX_BYTES), .NAL_PREFIX(NAL_PREFIX)) encoder (
        .clk, .reset, .in_valid(state == SEND_WORD && !reset),
        .in_data(pcm_word[8*sample_number[1:0]+:8]), .in_ready(sample_ready),
        .out_ready(byte_ready), .out_valid(byte_valid), .out_last(byte_last), .out_data(byte_data)
    );

    always_ff @(posedge clk) begin
        if (pixel_valid && pixel_ready && legal_word) raster[capture_address] <= pixel_data;
        if (state == READ_WORD) pcm_word <= raster[output_address];
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= CAPTURE;
            accepted_words <= 0;
            malformed <= 0;
            frame_good <= 0;
        end else case (state)
            CAPTURE: begin
                if (pixel_valid && pixel_ready) begin
                    if (legal_word) accepted_words <= accepted_words + 1'b1;
                    else malformed <= 1;
                end
                if (source_valid && source_ready) begin
                    frame_good <= source_good && !malformed && accepted_words == 12'(PICTURE_WORDS);
                    macroblock <= 0;
                    sample_number <= 0;
                    state <= source_good && !malformed && accepted_words == 12'(PICTURE_WORDS) ? READ_WORD : RESULT;
                end
            end
            READ_WORD: state <= SEND_WORD;
            SEND_WORD: if (sample_ready) begin
                if (sample_number == 383) begin
                    sample_number <= 0;
                    macroblock <= macroblock + 1'b1;
                    state <= (&macroblock) ? WAIT_TAIL : READ_WORD;
                end else begin
                    sample_number <= sample_number + 1'b1;
                    if (&sample_number[1:0]) state <= READ_WORD;
                end
            end
            WAIT_TAIL: if (byte_valid && byte_last && byte_ready) state <= RESULT;
            RESULT: if (frame_ready) begin
                accepted_words <= 0;
                malformed <= 0;
                state <= CAPTURE;
            end
            default: state <= CAPTURE;
        endcase
    end
endmodule

module prores_avc_pcm_viewport (
    input logic clk, reset,
    input logic in_valid, in_last,
    input logic [287:0] in_data,
    output logic in_ready,
    input logic byte_ready,
    output logic byte_valid, byte_last,
    output logic [7:0] byte_data,
    output logic frame_valid, frame_good,
    input logic frame_ready
);
    logic capture_open, pixel_valid, pixel_ready, source_valid, source_good, source_ready;
    logic [1:0] pixel_plane;
    logic [10:0] pixel_x, pixel_y;
    logic [31:0] pixel_data;

    prores_av1_fixed_ingress #(.X(864), .Y(480), .WIDTH(128), .HEIGHT(64)) ingress (.*);
    avc_pcm_viewport encode (.*);
endmodule
