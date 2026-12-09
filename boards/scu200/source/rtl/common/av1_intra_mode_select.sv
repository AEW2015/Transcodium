`timescale 1ns/1ps

// Small 16x16 luma intra decision. Compare DC, vertical, and horizontal
// prediction on even rows and columns. Directional modes are considered
// only when both reconstructed edges are available.
module av1_intra_mode_select (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic above_available, left_available,
    input logic [127:0] above_pixels, left_pixels,
    input logic [4:0] visible_rows,
    input logic row_valid,
    output logic row_ready,
    input logic [127:0] source_row,
    output logic mode_valid,
    input logic mode_ready,
    output logic [1:0] mode,
    output logic [7:0] dc_pixel
);
    typedef enum logic [1:0] { IDLE, SCORE, SELECT, RESULT } state_t;
    state_t state;
    localparam logic [1:0] DC = 0, VERTICAL = 1, HORIZONTAL = 2;
    logic [127:0] top_edge, left_edge;
    logic [4:0] rows;
    logic [3:0] row_index;
    logic directional;
    logic [14:0] dc_sad, vertical_sad, horizontal_sad;
    logic [11:0] dc_row, vertical_row, horizontal_row;
    logic [12:0] top_sum, left_sum;

    function automatic logic [7:0] abs_difference(input logic [7:0] a, b);
        return a >= b ? a - b : b - a;
    endfunction

    always_comb begin
        top_sum = 0;
        left_sum = 0;
        for (int i = 0; i < 16; i++) begin
            top_sum = top_sum + 13'(above_pixels[8*i+:8]);
            left_sum = left_sum + 13'(left_pixels[8*i+:8]);
        end
        dc_row = 0;
        vertical_row = 0;
        horizontal_row = 0;
        for (int i = 0; i < 16; i += 2) begin
            dc_row = dc_row + 12'(abs_difference(source_row[8*i+:8], dc_pixel));
            vertical_row = vertical_row + 12'(abs_difference(source_row[8*i+:8], top_edge[8*i+:8]));
            horizontal_row = horizontal_row +
                12'(abs_difference(source_row[8*i+:8], left_edge[8*row_index+:8]));
        end
    end

    assign start_ready = !reset && state == IDLE;
    assign row_ready = !reset && state == SCORE;
    assign mode_valid = !reset && state == RESULT;

    always_ff @(posedge clk) begin
        if (reset) state <= IDLE;
        else case (state)
            IDLE: if (start_valid) begin
                top_edge <= above_pixels;
                left_edge <= left_pixels;
                rows <= visible_rows;
                row_index <= 0;
                directional <= above_available && left_available;
                case ({above_available,left_available})
                    2'b11: dc_pixel <= 8'((top_sum + left_sum + 13'd16) >> 5);
                    2'b10: dc_pixel <= 8'((top_sum + 13'd8) >> 4);
                    2'b01: dc_pixel <= 8'((left_sum + 13'd8) >> 4);
                    default: dc_pixel <= 128;
                endcase
                dc_sad <= 0;
                vertical_sad <= 32;
                horizontal_sad <= 32;
                mode <= DC;
                state <= SCORE;
            end
            SCORE: if (row_valid) begin
                if (!row_index[0]) begin
                    dc_sad <= dc_sad + 15'(dc_row);
                    vertical_sad <= vertical_sad + 15'(vertical_row);
                    horizontal_sad <= horizontal_sad + 15'(horizontal_row);
                end
                row_index <= row_index + 1'b1;
                if ({1'b0,row_index} + 5'd1 == rows) state <= SELECT;
            end
            SELECT: begin
                if (directional && (vertical_sad < dc_sad || horizontal_sad < dc_sad))
                    mode <= vertical_sad < horizontal_sad ? VERTICAL : HORIZONTAL;
                state <= RESULT;
            end
            RESULT: if (mode_ready) state <= IDLE;
            default: state <= IDLE;
        endcase
    end
endmodule
