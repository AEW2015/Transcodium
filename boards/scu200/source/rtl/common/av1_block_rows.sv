`timescale 1ns/1ps

// Read source and colocated LAST rows through the pitched DDR word port
// or accept both predictor rows in a single packed source-address response.
// The caller supplies each plane's top-left byte address and an intra DC
// value computed from reconstructed edges. Pad unavailable bottom rows with
// the last visible row to keep the fixed-size transform interface.
module av1_block_rows #(
    parameter int N = 16,
    parameter bit PACKED_ROWS = 0,
    localparam int RI = $clog2(N),
    localparam int WI = N <= 4 ? 1 : $clog2(N/4)
) (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic [63:0] source_address, reference_address,
    input logic [15:0] pitch,
    input logic [RI:0] visible_rows,
    input logic inter,
    input logic [7:0] dc_pixel,

    output logic read_valid,
    input logic read_ready,
    output logic [63:0] read_address,
    input logic response_valid, response_error,
    output logic response_ready,
    input logic [31:0] response_word,
    // In packed mode, the low byte in each vector is the leftmost pixel.
    input logic [127:0] response_source_pixels, response_reference_pixels,

    output logic row_valid,
    input logic row_ready,
    output logic [RI-1:0] row_index,
    output logic [8*N-1:0] source_row, prediction_row,
    output logic result_valid, result_good,
    input logic result_ready
);
    typedef enum logic [2:0] { IDLE, REQUEST, RESPONSE, ROW, RESULT } state_t;
    state_t state;
    logic [63:0] source_line, reference_line;
    logic [15:0] row_stride;
    logic [RI-1:0] last_visible_row;
    logic [WI-1:0] word_index;
    logic inter_block, reading_reference;

    if (PACKED_ROWS && N > 16)
        initial $fatal(1,"Packed AV1 row port supports at most sixteen pixels");

    wire last_word = word_index == WI'(N/4-1);
    wire more_visible = row_index < last_visible_row;
    wire geometry_valid = visible_rows != 0 && visible_rows <= (RI+1)'(N) &&
                          source_address[1:0] == 0 && (!inter || reference_address[1:0] == 0) &&
                          pitch[1:0] == 0 && pitch >= 16'(N);

    assign start_ready = !reset && state == IDLE;
    assign read_valid = !reset && state == REQUEST;
    assign response_ready = !reset && state == RESPONSE;
    assign read_address = PACKED_ROWS ? source_line :
                          (reading_reference ? reference_line : source_line) + (64'(word_index) << 2);
    assign row_valid = !reset && state == ROW;
    assign result_valid = !reset && state == RESULT;

    always_ff @(posedge clk) begin
        if (reset) state <= IDLE;
        else case (state)
            IDLE: if (start_valid) begin
                source_line <= source_address;
                reference_line <= reference_address;
                row_stride <= pitch;
                last_visible_row <= RI'(visible_rows - 1'b1);
                inter_block <= inter;
                reading_reference <= 0;
                word_index <= 0;
                row_index <= 0;
                prediction_row <= {N{dc_pixel}};
                result_good <= geometry_valid;
                state <= geometry_valid ? REQUEST : RESULT;
            end
            REQUEST: if (read_ready) state <= RESPONSE;
            RESPONSE: if (response_valid) begin
                if (response_error) begin
                    result_good <= 0;
                    state <= RESULT;
                end else if (PACKED_ROWS) begin
                    source_row <= response_source_pixels[8*N-1:0];
                    if (inter_block) prediction_row <= response_reference_pixels[8*N-1:0];
                    state <= ROW;
                end else begin
                    if (reading_reference) prediction_row[32*word_index+:32] <= response_word;
                    else source_row[32*word_index+:32] <= response_word;
                    word_index <= last_word ? '0 : word_index + 1'b1;
                    if (last_word && (reading_reference || !inter_block)) state <= ROW;
                    else begin
                        if (last_word) reading_reference <= 1;
                        state <= REQUEST;
                    end
                end
            end
            ROW: if (row_ready) begin
                if (&row_index) state <= RESULT;
                else begin
                    row_index <= row_index + 1'b1;
                    if (more_visible) begin
                        source_line <= source_line + 64'(row_stride);
                        reference_line <= reference_line + 64'(row_stride);
                        reading_reference <= 0;
                        state <= REQUEST;
                    end
                end
            end
            RESULT: if (result_ready) state <= IDLE;
            default: state <= IDLE;
        endcase
    end
endmodule
