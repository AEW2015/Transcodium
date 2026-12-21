// Isolated two-pass luma scaler. Both ports carry packed pixels in raster order.
module scale_luma_q8_raster #(
    parameter int WIDTH = 3840,
    parameter int HEIGHT = 2160,
    parameter int LANES = 4
) (
    input logic clk, rst,
    input logic in_valid,
    output logic in_ready,
    input logic [2*LANES-1:0][7:0] in_pixels,
    output logic out_valid,
    input logic out_ready,
    output logic [LANES-1:0][7:0] out_pixels,
    output logic out_last
);
    localparam int INPUT_PIXELS = 2 * LANES;
    localparam int ROW_WORDS = WIDTH / INPUT_PIXELS;
    localparam int COL_BITS = ROW_WORDS > 1 ? $clog2(ROW_WORDS) : 1;
    localparam int ROW_BITS = $clog2(HEIGHT);
    localparam int FRAME_WORDS = ROW_WORDS * HEIGHT / 2;
    localparam int FRAME_BITS = $clog2(FRAME_WORDS);
    localparam logic [COL_BITS-1:0] LAST_COLUMN = COL_BITS'(ROW_WORDS - 1);

    initial begin
        if (LANES < 2 || WIDTH < INPUT_PIXELS || WIDTH % INPUT_PIXELS != 0 || HEIGHT < 4 || HEIGHT % 2 != 0)
            $error("invalid Q8 raster geometry");
    end

    logic hold_valid;
    logic [COL_BITS-1:0] held_column;
    logic [INPUT_PIXELS-1:0][7:0] held_pixels;
    logic [2:0][7:0] left_pixels, right_pixels;
    logic [INPUT_PIXELS+5:0][7:0] horizontal_window;
    logic [LANES-1:0][7:0][7:0] horizontal_samples, vertical_samples;
    logic h_ready, h_valid, h_out_valid, h_out_ready, h_fire, end_of_row;
    logic [LANES-1:0][7:0] h_pixels;

    assign end_of_row = held_column == LAST_COLUMN;
    assign in_ready = !rst && (!hold_valid || (!end_of_row && h_ready));
    assign h_valid = hold_valid && (end_of_row || in_valid);
    assign h_fire = h_valid && h_ready;
    assign right_pixels = end_of_row ? {3{held_pixels[INPUT_PIXELS-1]}} : in_pixels[2:0];
    assign horizontal_window = {right_pixels, held_pixels, left_pixels};
    for (genvar lane = 0; lane < LANES; ++lane) begin : window_lane
        assign horizontal_samples[lane] = horizontal_window[2*lane +: 8];
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            hold_valid <= 0;
            held_column <= 0;
        end else if (in_valid && in_ready) begin
            hold_valid <= 1;
            held_pixels <= in_pixels;
            held_column <= hold_valid ? held_column + 1'b1 : '0;
            left_pixels <= hold_valid ? held_pixels[INPUT_PIXELS-1 -: 3] : {3{in_pixels[0]}};
        end else if (h_fire) hold_valid <= 0;
    end

    scale_luma_q8_lanes #(.LANES(LANES)) horizontal (
        .clk, .rst, .in_valid(h_valid), .in_ready(h_ready), .in_samples(horizontal_samples),
        .out_valid(h_out_valid), .out_ready(h_out_ready), .out_pixels(h_pixels)
    );

    logic [COL_BITS-1:0] column;
    logic [ROW_BITS-1:0] row;
    logic flushing, final_flush_row, produces_row;
    logic write_fire, read_fire, read_slot_ready, read_slot_valid, v_ready;
    logic bypass_last;
    logic [LANES-1:0][7:0] bypass_word;
    logic [7:0][LANES-1:0][7:0] bank_pixels;
    logic [7:0][2:0] read_bank;
    int window_start;

    assign produces_row = int'(row) >= 4 && !row[0];
    assign read_slot_ready = !read_slot_valid || v_ready;
    assign h_out_ready = !rst && !flushing && (!produces_row || read_slot_ready);
    assign write_fire = h_out_valid && h_out_ready;
    assign read_fire = !rst && read_slot_ready && (flushing || (write_fire && produces_row));
    assign window_start = flushing ? (HEIGHT - 7 + 2 * int'(final_flush_row)) : int'(row) - 7;

    function automatic logic [2:0] row_bank(input int requested_row);
        if (requested_row < 0) return 0;
        if (requested_row >= HEIGHT) return 3'(HEIGHT - 1);
        return 3'(requested_row);
    endfunction

    for (genvar bank = 0; bank < 8; ++bank) begin : row_bank_storage
        logic [LANES-1:0][7:0] memory [ROW_WORDS];
        always_ff @(posedge clk) begin
            if (write_fire && 3'(row) == 3'(bank)) memory[column] <= h_pixels;
            if (read_fire) bank_pixels[bank] <= memory[column];
        end
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            column <= 0;
            row <= 0;
            flushing <= 0;
            final_flush_row <= 0;
            read_slot_valid <= 0;
        end else begin
            if (read_slot_ready) read_slot_valid <= read_fire;
            if (read_fire) begin
                bypass_last <= !flushing;
                bypass_word <= h_pixels;
                for (int tap = 0; tap < 8; ++tap)
                    read_bank[tap] <= row_bank(window_start + tap);
            end
            if (write_fire || (flushing && read_fire)) begin
                column <= column == LAST_COLUMN ? '0 : column + 1'b1;
                if (column == LAST_COLUMN) begin
                    if (flushing) begin
                        final_flush_row <= !final_flush_row;
                        if (final_flush_row) begin
                            row <= 0;
                            flushing <= 0;
                        end
                    end else if (row == ROW_BITS'(HEIGHT - 1)) flushing <= 1;
                    else row <= row + 1'b1;
                end
            end
        end
    end

    for (genvar lane = 0; lane < LANES; ++lane) begin : row_lane
        for (genvar tap = 0; tap < 8; ++tap) begin : tap_select
            assign vertical_samples[lane][tap] = tap == 7 && bypass_last ?
                                                  bypass_word[lane] : bank_pixels[read_bank[tap]][lane];
        end
    end
    scale_luma_q8_lanes #(.LANES(LANES)) vertical (
        .clk, .rst, .in_valid(read_slot_valid), .in_ready(v_ready), .in_samples(vertical_samples),
        .out_valid, .out_ready, .out_pixels
    );

    logic [FRAME_BITS-1:0] out_word;
    assign out_last = out_valid && out_word == FRAME_BITS'(FRAME_WORDS - 1);
    always_ff @(posedge clk) begin
        if (rst) out_word <= 0;
        else if (out_valid && out_ready) out_word <= out_last ? '0 : out_word + 1'b1;
    end
endmodule
