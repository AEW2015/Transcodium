`timescale 1ns/1ps
// Diagnostic PCIe tap for the on-chip encoder. Send each 128-byte record
// once it fills. No picture or complete entropy tile waits in this adapter.
module stream_pair (
    input logic clk, reset, pattern,
    input logic pixel_valid,
    input logic [1:0] pixel_plane,
    input logic [10:0] pixel_x, pixel_y,
    input logic [31:0] pixel_data,
    output logic pixel_ready,
    input logic source_valid, source_good,
    output logic source_ready,
    input logic [63:0] source_frame_id, source_capture_ticks,
    output logic capture_open,
    output logic byte_valid, byte_last, byte_key,
    output logic [67:0] byte_data,
    input logic byte_ready,
    output logic error
);
    logic finished, saved_key, saved_pattern;
    logic [63:0] frame_id, ticks;
    logic [31:0] tile_bytes;
    logic [19:0] raw_words;
    logic [31:0] first_half;
    logic [63:0] partial_tile;
    logic [7:0] raw_head, raw_tail, tile_head, tile_tail;
    logic [8:0] raw_count, tile_count;
    (* ram_style="distributed" *) logic [63:0] raw_fifo [0:255];
    (* ram_style="distributed" *) logic [63:0] tile_fifo [0:255];

    wire enc_ready, enc_valid, enc_last, enc_abort, enc_key;
    wire [7:0] enc_data;
    wire raw_room = !finished && !raw_count[8];
    wire tile_room = !finished && !tile_count[8];
    assign capture_open = !reset && !finished && !error;
    assign pixel_ready = enc_ready && raw_room;
    wire accept_raw = pixel_valid && pixel_ready;
    wire accept_tile = enc_valid && tile_room;
    wire put_raw = accept_raw && raw_words[0];
    wire put_tile = accept_tile && (&tile_bytes[2:0] || enc_last);
    av2_stream #(.AC(1'b1)) encoder (
        .clk, .reset, .pixel_valid(pixel_valid && raw_room), .pixel_ready(enc_ready),
        .pixel_x, .pixel_y, .pixel_plane, .pixel_data, .source_valid,
        .source_good, .source_ready, .byte_valid(enc_valid), .byte_data(enc_data),
        .byte_first(), .byte_last(enc_last), .byte_abort(enc_abort), .byte_key(enc_key),
        .byte_ready(tile_room)
    );

    typedef enum logic [1:0] {HEADER, COPY_RAW, COPY_TILE, FOOTER} tx_t;
    tx_t state;
    logic [3:0] lane;
    wire advance = !byte_valid || byte_ready;
    wire pop_raw = advance && state == COPY_RAW;
    wire pop_tile = advance && state == COPY_TILE && tile_count != 0;
    wire retired = byte_valid && byte_ready && byte_last;
    wire eligible_tile = tile_count >= 16 || (finished && tile_count != 0);
    wire eligible_raw = raw_count >= 16;
    // Cycles relative to the first accepted input word. Only count bytes
    // accepted by this DMA adapter. A codec error resets the whole request
    // through the existing clock bridge, never publishing a successful footer.
    logic [31:0] elapsed, first_cycle, last_cycle;
    always_ff @(posedge clk) begin
        if (reset || retired) begin
            elapsed <= 0;
            first_cycle <= 0;
            last_cycle <= 0;
        end else begin
            if (raw_words != 0 || accept_raw) elapsed <= elapsed + 1'b1;
            if (accept_tile && tile_bytes == 0) first_cycle <= elapsed;
            if (accept_tile && enc_last) last_cycle <= elapsed;
        end
    end
    wire [511:0] footer = {
        32'd0, 32'd80, 16'd3, 16'd1088, 16'd1080, 16'd1920,
        32'd3133440, tile_bytes, 16'd64, 16'd7, 32'h37525043,
        last_cycle, first_cycle, 30'd0, saved_pattern, saved_key, 32'd187500000, ticks, frame_id
    };
    logic [63:0] packed_tile;
    always_comb begin
        packed_tile = partial_tile;
        packed_tile[tile_bytes[2:0]*8+:8] = enc_data;
    end
    always_ff @(posedge clk) begin
        if (put_raw) raw_fifo[raw_tail] <= {pixel_data,first_half};
        if (put_tile) tile_fifo[tile_tail] <= packed_tile;
        if (reset || retired) begin
            finished <= 0;
            raw_words <= 0;
            tile_bytes <= 0;
            partial_tile <= 0;
            raw_head <= 0;
            raw_tail <= 0;
            tile_head <= 0;
            tile_tail <= 0;
            raw_count <= 0;
            tile_count <= 0;
            error <= 0;
        end else begin
            if (!finished) saved_key <= enc_key;
            if (accept_raw) begin
                raw_words <= raw_words + 1'b1;
                first_half <= pixel_data;
                if (raw_words == 0) saved_pattern <= pattern;
                else if (pattern != saved_pattern) error <= 1;
            end
            if (accept_tile) begin
                tile_bytes <= tile_bytes + 1'b1;
                partial_tile <= put_tile ? 0 : packed_tile;
                if (enc_abort || tile_bytes >= 814080) error <= 1;
                if (enc_last) begin
                    if (raw_words != 783360 || !source_good || pattern != saved_pattern)
                        error <= 1;
                    frame_id <= source_frame_id;
                    ticks <= source_capture_ticks;
                    finished <= 1;
                end
            end
            if (put_raw) raw_tail <= raw_tail + 1'b1;
            if (put_tile) tile_tail <= tile_tail + 1'b1;
            if (pop_raw) raw_head <= raw_head + 1'b1;
            if (pop_tile) tile_head <= tile_head + 1'b1;
            raw_count <= raw_count + 9'(put_raw) - 9'(pop_raw);
            tile_count <= tile_count + 9'(put_tile) - 9'(pop_tile);
        end
    end

    // Raw records contain the original camera word order. Only the final
    // tile record may be short. Zero padding is excluded from tile_bytes.
    always_ff @(posedge clk) begin
        if (reset || retired) begin
            state <= HEADER;
            byte_valid <= 0;
            byte_last <= 0;
            lane <= 0;
        end else if (advance) begin
            byte_valid <= 1;
            byte_last <= 0;
            byte_key <= saved_key;
            case (state)
                HEADER: begin
                    lane <= 0;
                    byte_data <= {4'd8,63'd0,eligible_tile};
                    if (eligible_tile) state <= COPY_TILE;
                    else if (eligible_raw) state <= COPY_RAW;
                    else begin
                        byte_valid <= 0;
                        if (finished && !error && raw_count == 0) state <= FOOTER;
                    end
                end
                COPY_RAW, COPY_TILE: begin
                    if (state == COPY_RAW) byte_data <= {4'd8,raw_fifo[raw_head]};
                    else byte_data <= {4'd8,tile_count != 0 ? tile_fifo[tile_head] : 64'd0};
                    lane <= lane + 1'b1;
                    if (&lane) state <= HEADER;
                end
                FOOTER: begin
                    byte_data <= {4'd8,footer[lane[2:0]*64+:64]};
                    byte_last <= &lane[2:0];
                    lane <= lane + 1'b1;
                end
                default: state <= HEADER;
            endcase
        end
    end
endmodule
