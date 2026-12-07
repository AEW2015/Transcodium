// QOI encoder with a ready/valid RGBA pixel input and byte output.
module qoi_encoder #(
    parameter int OVERLAP_DRAIN = 0
) (
    input  logic        clk, rst,
    input  logic        frame_valid,
    output logic        frame_ready,
    input  logic [15:0] width, height,
    input  logic        rgba,
    input  logic        pixel_valid,
    output logic        pixel_ready,
    input  logic [31:0] pixel_rgba,
    output logic        byte_valid,
    input  logic        byte_ready,
    output logic [7:0]  byte_data,
    output logic        byte_last
);
    typedef enum logic [1:0] {IDLE, PIXELS, END_MARKER, DRAIN} state_t;
    state_t state;
    logic [111:0] pending_bytes;
    logic [3:0] pending_count;
    logic [31:0] pixels_left, previous, pixel;
    logic [31:0] index_pixels [64];
    logic [5:0] run_length, hash;
    logic with_alpha, flush_run, pixel_slot;
    logic signed [7:0] dr, dg, db;
    logic signed [9:0] dr_dg, db_dg;
    logic [1:0] delta_r, delta_g, delta_b;
    logic [5:0] luma_g;
    logic [3:0] luma_r, luma_b;
    logic [7:0] run_opcode;

    assign frame_ready = state == IDLE && !rst;
    assign pixel = with_alpha ? pixel_rgba : {pixel_rgba[31:8], 8'hff};
    assign flush_run = run_length != 0 && pixel != previous;
    assign pixel_slot = pending_count == 0
                        || (OVERLAP_DRAIN != 0 && pending_count == 1 && byte_ready);
    assign pixel_ready = state == PIXELS && pixel_slot && !flush_run && !rst;
    assign byte_valid = pending_count != 0 && !rst;
    assign byte_data = pending_bytes[111:104];
    assign byte_last = byte_valid && state == DRAIN && pending_count == 1;
    assign hash = pixel[29:24] * 6'd3 + pixel[21:16] * 6'd5
                  + pixel[13:8] * 6'd7 + pixel[5:0] * 6'd11;
    assign dr = $signed(pixel[31:24] - previous[31:24]);
    assign dg = $signed(pixel[23:16] - previous[23:16]);
    assign db = $signed(pixel[15:8] - previous[15:8]);
    assign dr_dg = 10'(dr) - 10'(dg);
    assign db_dg = 10'(db) - 10'(dg);
    assign delta_r = 2'(dr + 8'sd2);
    assign delta_g = 2'(dg + 8'sd2);
    assign delta_b = 2'(db + 8'sd2);
    assign luma_g = 6'(dg + 8'sd32);
    assign luma_r = 4'(dr_dg + 10'sd8);
    assign luma_b = 4'(db_dg + 10'sd8);
    assign run_opcode = {2'b11, run_length - 6'd1};

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            pending_count <= 0;
            run_length <= 0;
        end else if (byte_valid && !(state == PIXELS && pixel_slot && pixel_valid)) begin
            if (byte_ready) begin
                pending_bytes <= pending_bytes << 8;
                pending_count <= pending_count - 4'd1;
                if (byte_last)
                    state <= IDLE;
            end
        end else if (frame_ready && frame_valid && width != 0 && height != 0) begin
            for (int i = 0; i < 64; i++)
                index_pixels[i] <= 0;
            previous <= 32'h000000ff;
            with_alpha <= rgba;
            run_length <= 0;
            pixels_left <= {16'd0, width} * {16'd0, height};
            pending_bytes <= {32'h716f6966, 16'd0, width, 16'd0, height,
                              rgba ? 8'd4 : 8'd3, 8'd0};
            pending_count <= 14;
            state <= PIXELS;
        end else if (state == PIXELS && pixel_valid) begin
            // The sink accepted the old group's last byte. A new opcode below
            // can replace it on the same edge, or a run can leave the buffer empty.
            if (OVERLAP_DRAIN != 0)
                pending_count <= 0;
            if (flush_run) begin
                pending_bytes <= {run_opcode, 104'd0};
                pending_count <= 1;
                run_length <= 0;
            end else begin
                pixels_left <= pixels_left - 32'd1;
                if (pixels_left == 1)
                    state <= END_MARKER;
                previous <= pixel;
                index_pixels[hash] <= pixel;
                if (pixel == previous) begin
                    if (run_length == 61 || pixels_left == 1) begin
                        pending_bytes <= {2'b11, run_length, 104'd0};
                        pending_count <= 1;
                        run_length <= 0;
                    end else
                        run_length <= run_length + 6'd1;
                end else if (index_pixels[hash] == pixel) begin
                    pending_bytes <= {2'b00, hash, 104'd0};
                    pending_count <= 1;
                end else if (pixel[7:0] != previous[7:0]) begin
                    pending_bytes <= {8'hff, pixel, 72'd0};
                    pending_count <= 5;
                end else if (dr >= -2 && dr <= 1 && dg >= -2 && dg <= 1 && db >= -2 && db <= 1) begin
                    pending_bytes <= {2'b01, delta_r, delta_g, delta_b, 104'd0};
                    pending_count <= 1;
                end else if (dg >= -32 && dg <= 31
                             && dr_dg >= -8 && dr_dg <= 7 && db_dg >= -8 && db_dg <= 7) begin
                    pending_bytes <= {2'b10, luma_g, luma_r, luma_b, 96'd0};
                    pending_count <= 2;
                end else begin
                    pending_bytes <= {8'hfe, pixel[31:8], 80'd0};
                    pending_count <= 4;
                end
            end
        end else if (state == END_MARKER) begin
            pending_bytes <= {64'd1, 48'd0};
            pending_count <= 8;
            state <= DRAIN;
        end
    end
endmodule
