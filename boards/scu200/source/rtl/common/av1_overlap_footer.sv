`timescale 1ns/1ps

// The PCIe requester supplies the raw prefix from the leased source surface.
// Forward native AV1 bytes and append their common sensor metadata.
module av1_overlap_footer #(
    parameter int WIDTH = 1920,
    parameter int HEIGHT = 1088,
    parameter int VISIBLE_HEIGHT = 1080
) (
    input logic clk, reset,
    input logic encoded_valid, encoded_last, encoded_key,
    input logic [7:0] encoded_data,
    output logic encoded_ready,
    input logic picture_valid, picture_good,
    input logic [63:0] picture_frame_id, picture_capture_ticks,
    output logic picture_ready,
    output logic byte_valid, byte_last, byte_key,
    output logic [7:0] byte_data,
    input logic byte_ready,
    output logic error
);
    typedef enum logic [1:0] {ENCODED, WAIT_PICTURE, FOOTER} state_t;
    state_t state;
    logic [31:0] encoded_bytes;
    logic [63:0] frame_id, capture_ticks;
    logic [5:0] footer_index;
    logic key;
    localparam int RAW_BYTES = WIDTH*HEIGHT*3/2;
    wire [511:0] footer = {80'd0, 16'(HEIGHT), 16'(VISIBLE_HEIGHT), 16'(WIDTH),
                           32'(RAW_BYTES), encoded_bytes, 16'd64, 16'd5, 32'h35525043,
                           96'd0, 32'd187500000, capture_ticks, frame_id};

    assign encoded_ready = !reset && state == ENCODED && byte_ready;
    assign picture_ready = !reset && state == WAIT_PICTURE && !error;
    assign byte_valid = !reset && ((state == ENCODED && encoded_valid) || state == FOOTER);
    assign byte_data = state == ENCODED ? encoded_data : footer[8*footer_index+:8];
    assign byte_last = state == FOOTER && footer_index == 63;
    assign byte_key = state == ENCODED ? encoded_key : key;

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= ENCODED;
            encoded_bytes <= 0;
            error <= 0;
        end else case (state)
            ENCODED: if (encoded_valid && encoded_ready) begin
                encoded_bytes <= encoded_bytes+1;
                if (encoded_bytes == 0) key <= encoded_key;
                if (encoded_last) state <= WAIT_PICTURE;
            end
            WAIT_PICTURE: if (picture_valid && picture_ready) begin
                if (picture_good) begin
                    frame_id <= picture_frame_id;
                    capture_ticks <= picture_capture_ticks;
                    footer_index <= 0;
                    state <= FOOTER;
                end else error <= 1;
            end
            FOOTER: if (byte_valid && byte_ready) begin
                if (byte_last) begin
                    state <= ENCODED;
                    encoded_bytes <= 0;
                end else footer_index <= footer_index+1'b1;
            end
            default: state <= ENCODED;
        endcase
    end
endmodule
