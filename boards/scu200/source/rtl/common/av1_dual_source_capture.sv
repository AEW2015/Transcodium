`timescale 1ns/1ps

// The capture writer owns one source slot while the encoder owns the other.
// A source becomes readable after the writer retires its last AXI response.
module av1_dual_source_capture #(
    parameter bit TRACK_RAW_LEASE = 0
) (
    input logic clk, reset,
    input logic pixel_valid,
    input logic [1:0] pixel_plane,
    input logic [10:0] pixel_x, pixel_y,
    input logic [31:0] pixel_data,
    input logic frame_valid, frame_good,
    input logic [63:0] frame_id, frame_capture_ticks,
    output logic capture_open, pixel_ready, frame_ready,

    output logic prepared_valid, prepared_good,
    output logic [63:0] prepared_base,
    output logic prepared_slot,
    output logic [63:0] prepared_frame_id,
    input logic prepared_ready,
    input logic result_valid, result_good,
    output logic [63:0] picture_frame_id, picture_capture_ticks,
    input logic raw_release_valid, raw_release_slot, raw_release_good,
    input logic [63:0] raw_release_frame_id,
    output logic raw_release_ready, raw_lease_error,

    output logic write_valid, write_flush,
    output logic [63:0] write_address,
    output logic [31:0] write_word,
    input logic write_ready, write_idle, memory_error
);
    localparam int WIDTH = 1920, HEIGHT = 1088;
    localparam int Y_PITCH = 2048, C_PITCH = 1024;
    localparam int LUMA_WORDS = WIDTH * HEIGHT / 4;
    localparam int CHROMA_WORDS = LUMA_WORDS / 4;
    localparam int Y_COUNT_BITS = $clog2(LUMA_WORDS + 1);
    localparam int C_COUNT_BITS = $clog2(CHROMA_WORDS + 1);
    localparam logic [63:0] SOURCE_0 = 64'h84000000;
    localparam logic [63:0] SOURCE_1 = 64'h84c00000;
    localparam logic [21:0] U_OFFSET = 22'(Y_PITCH * HEIGHT);
    localparam logic [21:0] V_OFFSET = U_OFFSET + 22'(C_PITCH * (HEIGHT / 2));

    typedef enum logic [1:0] {CAPTURE, FLUSH, PREPARED} state_t;
    state_t state;
    logic capture_bank, encode_bank, encoding, failed, frame_accepted, malformed;
    logic [Y_COUNT_BITS-1:0] y_words;
    logic [C_COUNT_BITS-1:0] u_words, v_words;
    logic [63:0] captured_frame_id, captured_ticks;
    logic [1:0] raw_owned;
    logic [63:0] raw_frame_id [2];
    wire luma = pixel_plane == 0;
    wire cb = pixel_plane == 1;
    wire legal_position = pixel_plane != 3 && pixel_x[1:0] == 0 &&
                          pixel_x < (luma ? 11'(WIDTH) : 11'(WIDTH/2)) &&
                          pixel_y < (luma ? 11'(HEIGHT) : 11'(HEIGHT/2));
    wire word_room = luma ? y_words < Y_COUNT_BITS'(LUMA_WORDS) :
                           (cb ? u_words : v_words) < C_COUNT_BITS'(CHROMA_WORDS);
    wire legal_word = legal_position && word_room;
    wire complete_picture = y_words == Y_COUNT_BITS'(LUMA_WORDS) &&
                            u_words == C_COUNT_BITS'(CHROMA_WORDS) &&
                            v_words == C_COUNT_BITS'(CHROMA_WORDS);
    wire [21:0] plane_offset = luma ? {pixel_y,pixel_x} :
        (cb ? U_OFFSET : V_OFFSET) + {1'b0,pixel_y,pixel_x[9:0]};
    wire bad_result = encoding && result_valid && !result_good;
    wire active = !reset && !failed && !bad_result && !raw_lease_error;

    assign capture_open = active && state == CAPTURE && (!encoding || capture_bank != encode_bank) &&
                          (!TRACK_RAW_LEASE || !raw_owned[capture_bank]);
    assign pixel_ready = capture_open && (!legal_word || write_ready);
    assign frame_ready = capture_open && !pixel_valid;
    assign prepared_valid = active && state == PREPARED && !encoding;
    assign prepared_base = capture_bank ? SOURCE_1 : SOURCE_0;
    assign prepared_slot = capture_bank;
    assign prepared_frame_id = captured_frame_id;
    assign write_valid = capture_open && pixel_valid && legal_word;
    assign write_flush = !reset && (state == FLUSH || failed);
    assign write_address = {prepared_base[63:22],plane_offset};
    assign write_word = pixel_data;

    // The encoder lease ends at its result. The independent DMA keeps
    // its own lease until the posted-write fence releases the source.
    assign raw_release_ready = TRACK_RAW_LEASE && !reset;
    if (TRACK_RAW_LEASE) begin : raw_source_leases
        always_ff @(posedge clk) begin
            if (reset) begin
                raw_owned <= 0;
                raw_lease_error <= 0;
            end else begin
                if (raw_release_valid && raw_release_ready) begin
                    if (!raw_owned[raw_release_slot] || !raw_release_good ||
                        raw_release_frame_id != raw_frame_id[raw_release_slot])
                        raw_lease_error <= 1;
                    else raw_owned[raw_release_slot] <= 0;
                end
                if (prepared_valid && prepared_ready && prepared_good) begin
                    raw_owned[capture_bank] <= 1;
                    raw_frame_id[capture_bank] <= captured_frame_id;
                end
            end
        end
    end else begin : no_raw_lease
        assign raw_owned = 0;
        assign raw_lease_error = 0;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= CAPTURE;
            capture_bank <= 0;
            encode_bank <= 0;
            encoding <= 0;
            failed <= 0;
            malformed <= 0;
            y_words <= 0;
            u_words <= 0;
            v_words <= 0;
        end else if (bad_result) begin
            failed <= 1;
        end else if (!failed) begin
            if (encoding && result_valid)
                encoding <= 0;

            case (state)
                CAPTURE: begin
                    if (pixel_valid && pixel_ready) begin
                        if (!legal_word) malformed <= 1;
                        else case (pixel_plane)
                            0: y_words <= y_words + 1'b1;
                            1: u_words <= u_words + 1'b1;
                            2: v_words <= v_words + 1'b1;
                            default: ;
                        endcase
                    end
                    if (frame_valid && frame_ready) begin
                        frame_accepted <= frame_good && complete_picture && !malformed;
                        captured_frame_id <= frame_id;
                        captured_ticks <= frame_capture_ticks;
                        state <= FLUSH;
                    end
                end
                FLUSH: if (write_idle) begin
                    prepared_good <= frame_accepted && !memory_error;
                    state <= PREPARED;
                end
                PREPARED: if (prepared_valid && prepared_ready) begin
                    // Switch only after the descriptor is accepted. The
                    // opposite slot was released by the previous result.
                    encode_bank <= capture_bank;
                    picture_frame_id <= captured_frame_id;
                    picture_capture_ticks <= captured_ticks;
                    encoding <= 1;
                    capture_bank <= !capture_bank;
                    failed <= !prepared_good;
                    malformed <= 0;
                    y_words <= 0;
                    u_words <= 0;
                    v_words <= 0;
                    state <= CAPTURE;
                end
                default: state <= CAPTURE;
            endcase
        end
    end
endmodule
