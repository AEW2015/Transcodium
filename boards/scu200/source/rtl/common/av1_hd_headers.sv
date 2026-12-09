`timescale 1ns/1ps

// Profile 0, 8-bit 4:2:0, 64x64 superblocks and two tile columns.
// Inter pictures use slot 0 as LAST and refresh that slot.
// Both frame types adapt CDFs within a tile and start each tile from defaults.
// Byte zero occupies the low eight bits, as on av1_backend_replay's interface.
module av1_hd_headers #(
    parameter int WIDTH = 1920, HEIGHT = 1080, TILE_SPLIT = 1024,
    parameter int RENDER_HEIGHT = HEIGHT
) (
    input logic keyframe,
    input logic [7:0] base_qindex,
    output logic valid,
    output logic [119:0] prefix,
    output logic [4:0] prefix_length,
    output logic [143:0] frame_header,
    output logic [7:0] frame_header_length,
    output logic [2:0] tile_size_bytes
);
    function automatic int ns_length(input int range, value);
        if (range <= 1) return 0;
        return $clog2(range) - (value < (1 << $clog2(range))-range);
    endfunction

    function automatic int ns_code(input int range, value);
        int cutoff;
        cutoff = (1 << $clog2(range)) - range;
        return value < cutoff ? value : value + cutoff;
    endfunction

    localparam int COLS = (WIDTH+63)/64, ROWS = (HEIGHT+63)/64, FIRST_COLS = TILE_SPLIT/64;
    localparam int FIRST_BITS = ns_length(COLS,FIRST_COLS-1);
    localparam int SECOND_BITS = ns_length(COLS-FIRST_COLS,COLS-FIRST_COLS-1);
    localparam int ROW_BITS = ns_length(ROWS,ROWS-1);
    localparam int TILE_BITS = 1+FIRST_BITS+SECOND_BITS+ROW_BITS+3;
    localparam int RENDER_BITS = RENDER_HEIGHT == HEIGHT ? 1 : 33;
    localparam logic [RENDER_BITS-1:0] RENDER_SIZE = RENDER_HEIGHT == HEIGHT ? '0 :
        RENDER_BITS'({1'b1,16'(WIDTH-1),16'(RENDER_HEIGHT-1)});
    localparam int KEY_BITS = 7+RENDER_BITS+TILE_BITS+14+16+2;
    localparam int INTER_BITS = 42+RENDER_BITS+TILE_BITS+14+16+10;
    localparam int KEY_BYTES = (KEY_BITS+7)/8, INTER_BYTES = (INTER_BITS+7)/8;
    localparam logic [87:0] SEQUENCE_PAYLOAD = {
        24'b0,                      // Main profile, one operating point, no timing model
        5'd8, 1'b0,                 // Level 4.0, main tier
        4'd10, 4'd10, 11'(WIDTH-1), 11'(HEIGHT-1),
        4'b0,                       // No frame IDs or intra filters, 64x64 superblocks
        5'b0,                       // No interintra, compound tools, warp, dual filter, order hints
        2'b0,                       // Disable screen content tools
        3'b0,                       // No superres, CDEF, or restoration
        7'b0,                       // 8-bit 4:2:0, studio range, no color description or UV deltas
        1'b0,                       // No film grain
        1'b1, 5'b0                  // Sequence OBU trailing bits
    };
    localparam logic [119:0] KEY_PREFIX = {8'h12, 8'h00, 8'h0a, 8'd11, SEQUENCE_PAYLOAD};
    // Explicit widths, one tile row, context-update tile 0, three tile-size bytes.
    localparam logic [TILE_BITS-1:0] TILES = TILE_BITS'(
        (((ns_code(COLS,FIRST_COLS-1) << SECOND_BITS) | ns_code(COLS-FIRST_COLS,COLS-FIRST_COLS-1))
         << ROW_BITS | ns_code(ROWS,ROWS-1)) << 3 | 2);
    wire [13:0] quantization = {base_qindex, 6'b0}; // No deltas, matrices, or segmentation
    wire [KEY_BYTES*8-1:0] key_header = {
        6'b000100, RENDER_SIZE, 1'b1, TILES, quantization,
        16'b0, 1'b0, 1'b1, {(KEY_BYTES*8-KEY_BITS){1'b0}}
    };
    wire [INTER_BYTES*8-1:0] inter_header = {
        1'b0, 2'b01, 1'b1, 1'b1, 1'b0, 1'b0, // Displayed error-resilient inter
        8'b1, 21'b0,               // Refresh slot 0 and index each reference at slot 0
        RENDER_SIZE, 1'b0,         // Render dimensions and no high-precision MV
        1'b0, 2'b0, 1'b0,          // Fixed regular filter and fixed motion mode
        1'b1,                      // Discard tile CDFs at frame end
        TILES, quantization, 16'b0,
        1'b0, 1'b0, 1'b1, 7'b0, {(INTER_BYTES*8-INTER_BITS){1'b0}}
    };

    if (WIDTH < 80 || WIDTH > 2048 || HEIGHT < 8 || HEIGHT > 1088 ||
        RENDER_HEIGHT < 8 || RENDER_HEIGHT > HEIGHT || INTER_BYTES > $bits(frame_header)/8 ||
        TILE_SPLIT < 64 || TILE_SPLIT % 64 != 0 || FIRST_COLS >= COLS) begin
        initial $fatal(1,"Unsupported two-tile AV1 geometry");
    end

    assign valid = base_qindex != 0;
    assign prefix_length = keyframe ? 5'd15 : 5'd2;
    assign frame_header_length = keyframe ? 8'(KEY_BYTES) : 8'(INTER_BYTES);
    assign tile_size_bytes = 3'd3;
    for (genvar i = 0; i < 15; i++) begin : prefix_bytes
        if (i < 2)
            assign prefix[8*i+:8] = KEY_PREFIX[119-8*i-:8];
        else
            assign prefix[8*i+:8] = keyframe ? KEY_PREFIX[119-8*i-:8] : 8'd0;
    end
    for (genvar i = 0; i < $bits(frame_header)/8; i++) begin : frame_bytes
        if (i < KEY_BYTES)
            assign frame_header[8*i+:8] = keyframe ?
                key_header[KEY_BYTES*8-1-8*i-:8] : inter_header[INTER_BYTES*8-1-8*i-:8];
        else if (i < INTER_BYTES)
            assign frame_header[8*i+:8] = keyframe ? 8'd0 : inter_header[INTER_BYTES*8-1-8*i-:8];
        else
            assign frame_header[8*i+:8] = 8'd0;
    end
endmodule
