`timescale 1ns/1ps

// Coordinate-tagged scaler output to CTU-raster Y/Cb/Cr order. The scaler
// provides each aligned word once and reports its final status independently.
module hevc_main_viewport_capture (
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
    localparam int Y_WORDS = 2048, CHROMA_WORDS = 512;
    localparam int PICTURE_WORDS = Y_WORDS + 2*CHROMA_WORDS;
    typedef enum logic [2:0] {CAPTURE, START_FRAME, READ_WORD, SEND_WORD, WAIT_TAIL, RESULT} state_t;
    state_t state;
    (* ram_style = "block" *) logic [31:0] raster[PICTURE_WORDS];
    logic [31:0] word_data;
    logic [11:0] accepted_words;
    logic malformed;
    logic [4:0] ctu;
    logic [6:0] word_number;
    logic encoder_ready, sample_ready, encoder_error;

    wire capture_luma = pixel_plane == 0;
    wire legal_word = pixel_plane < 3 && pixel_x[1:0] == 0 &&
                      pixel_x < (capture_luma ? 11'd128 : 11'd64) &&
                      pixel_y < (capture_luma ? 11'd64 : 11'd32) &&
                      accepted_words < 12'(PICTURE_WORDS);
    wire [11:0] capture_address = capture_luma ? {1'b0, pixel_y[5:0], pixel_x[6:2]} :
        (pixel_plane == 1 ? 12'(Y_WORDS) : 12'(Y_WORDS+CHROMA_WORDS)) +
        {3'b0, pixel_y[4:0], pixel_x[5:2]};
    wire last_sample = ctu == 31 && word_number == 95;
    wire refill_word = state == SEND_WORD && sample_ready && !last_sample;
    // Accepting the current word clocks in the next
    // synchronous RAM response. During encoder stalls, hold the current word.
    wire [4:0] read_ctu = (state == SEND_WORD && word_number == 95) ? ctu + 1'b1 : ctu;
    wire [6:0] read_word = state == SEND_WORD ?
        (word_number == 95 ? 7'd0 : word_number + 1'b1) : word_number;
    wire read_luma = !read_word[6];
    wire [11:0] output_address = read_luma ?
        {1'b0, read_ctu[4:3], read_word[5:2], read_ctu[2:0], read_word[1:0]} :
        (read_word[4] ? 12'(Y_WORDS+CHROMA_WORDS) : 12'(Y_WORDS)) +
        {3'b0, read_ctu[4:3], read_word[3:1], read_ctu[2:0], read_word[0]};
    wire approved = source_good && !malformed && accepted_words == 12'(PICTURE_WORDS);

    assign capture_open = !reset && state == CAPTURE;
    assign pixel_ready = capture_open;
    assign source_ready = capture_open && !pixel_valid;
    assign frame_valid = !reset && state == RESULT;

    hevc_main_viewport encoder (
        .clk, .reset, .start(state == START_FRAME), .start_ready(encoder_ready),
        .pixel_valid(state == SEND_WORD), .pixel_ready(sample_ready),
        .pixel_data(word_data),
        .pixel_last(last_sample),
        .byte_ready, .byte_valid, .byte_last, .byte_data, .error(encoder_error)
    );

    always_ff @(posedge clk) begin
        if (pixel_valid && pixel_ready && legal_word) raster[capture_address] <= pixel_data;
        if (state == READ_WORD || refill_word) word_data <= raster[output_address];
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
                    frame_good <= approved;
                    ctu <= 0;
                    word_number <= 0;
                    state <= approved ? START_FRAME : RESULT;
                end
            end
            START_FRAME: if (encoder_ready) state <= READ_WORD;
            READ_WORD: state <= SEND_WORD;
            SEND_WORD: if (sample_ready) begin
                if (word_number == 95) begin
                    word_number <= 0;
                    ctu <= ctu + 1'b1;
                    if (last_sample) state <= WAIT_TAIL;
                end else begin
                    word_number <= word_number + 1'b1;
                end
            end
            WAIT_TAIL: if (encoder_error || (byte_valid && byte_last && byte_ready)) begin
                frame_good <= !encoder_error;
                state <= RESULT;
            end
            RESULT: if (frame_ready) begin
                accepted_words <= 0;
                malformed <= 0;
                state <= CAPTURE;
            end
            default: state <= CAPTURE;
        endcase
    end
endmodule

module prores_hevc_main_viewport (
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
    hevc_main_viewport_capture encode (.*);
endmodule
