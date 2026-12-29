`timescale 1ns/1ps
// Single-tile AV2 stream with per-frame base Q. Tested at 320x240.
// Luma and chroma AC, adaptive CDF and one refreshed reference.
// See verify.py for an independent host oracle and the sequence fields.
// Reset at stream boundaries only. Keep temporal history across DMA commands.
module av2_packet #(
    parameter integer WIDTH=320, HEIGHT=240
) (
    input logic [7:0] base_q,
    input logic clk, reset,
    input logic tile_valid, tile_last, tile_error, tile_key,
    input logic [7:0] tile_data,
    output logic tile_ready, out_valid, out_first, out_last, out_abort, out_key,
    output logic [7:0] out_data,
    input logic out_ready,
    output logic [15:0] out_length
);
    localparam bit SUPPORTED = (WIDTH == 320 && HEIGHT == 240) ||
                               (WIDTH == 640 && HEIGHT == 360);
    // 23-byte sequence OBU including its length. 11-bit coded dimensions,
    // SB64, crop bottom by 16 or 24 rows, no optional tools, one tile.
    localparam logic [183:0] SEQ = WIDTH == 320 ?
        184'h1604804d003544fc7ff844000003a800000000a0de04a1 :
        184'h1604804d003549fcbff864000003a800000000a0de04a1;
    typedef enum logic [2:0] {COLLECT, PREP, PREFIX, SIZE, FRAME, PAYLOAD, FAIL} state_t;
    state_t state;
    logic [14:0] count, remaining;
    logic [7:0] next_hint, hint;
    logic [4:0] phase;
    logic [7:0] saved_q;
    logic [71:0] frame_bits;
    logic [199:0] prefix_bits;
    logic [14:0] leb;
    logic damaged;
    logic [13:0] read_addr;
    logic [7:0] read_data;
    (* syn_ramstyle = "block_ram" *) logic [7:0] tile [0:4095];

    wire accept = tile_valid && tile_ready;
    wire retire = out_valid && out_ready;
    wire bad = damaged || tile_error || (|count[14:12]) ||
               (count != 0 && out_key != tile_key) ||
               (!tile_key && (next_hint == 0 || next_hint >= 120));
    // Length covers type, uncompressed frame header and all tile bytes.
    wire [14:0] obu_size = count + (out_key ? 15'd7 : 15'd9);
    wire [4:0] leb_len = obu_size[14] ? 5'd3 : |obu_size[13:7] ? 5'd2 : 5'd1;
    wire more_size = |leb[14:7];

    always_comb begin
        tile_ready = state == COLLECT && !reset;
        out_valid = !reset && (state != COLLECT && state != PREP);
        out_first = (state == PREFIX && phase == 0) || state == FAIL;
        out_last = (state == PAYLOAD && remaining == 1) || state == FAIL;
        out_abort = state == FAIL;
        case (state)
            PREFIX: out_data = prefix_bits[199:192];
            SIZE: out_data = {more_size,leb[6:0]};
            FRAME: out_data = frame_bits[71:64];
            PAYLOAD: out_data = read_data;
            default: out_data = 8'd0;
        endcase
    end

    // Single synchronous port. Prefetch on acceptance of the last header
    // byte. Never advance the RAM address while the output is stalled.
    wire fetch = retire && ((state == FRAME && phase == 0) ||
                            (state == PAYLOAD && remaining > 1));
    always_ff @(posedge clk) begin
        if (accept && !(|count[14:12])) tile[count[11:0]] <= tile_data;
        else if (fetch) read_data <= tile[read_addr[11:0]];
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= COLLECT;
            count <= 0;
            next_hint <= 0;
            damaged <= 0;
            out_key <= 0;
            out_length <= 0;
        end else begin
            if (fetch) read_addr <= read_addr + 1'b1;
            case (state)
                COLLECT: if (accept) begin
                    if (count == 0) begin
                        out_key <= tile_key; saved_q <= base_q;
                        hint <= tile_key ? 8'd0 : next_hint;
                    end
                    if (!count[14]) count <= count + 1'b1;
                    if (bad) damaged <= 1;
                    if (tile_last) begin
                        state <= (bad || !SUPPORTED) ? FAIL : PREP;
                        out_length <= 0;
                    end
                end
                PREP: begin
                    read_addr <= 0;
                    remaining <= count;
                    phase <= 0;
                    prefix_bits <= {16'h0108,SEQ}; // temporal delimiter, then optional sequence
                    leb <= obu_size;
                    frame_bits <= out_key ? {(64'h10f00161d03c1000 ^ (64'(saved_q ^ 8'd176)<<33)),8'd0} :
                                  // Explicit primary reference zero with forward context after the first inter.
                                  {8'h1c,6'b111110,hint,(hint==1 ? 2'b11 : 2'b10),((hint==1 ? 48'hf0179d03c040 : 48'h10179d03c040) ^ (48'(saved_q ^ 8'd188)<<29))};
                    out_length <= {1'b0,obu_size} + (out_key ? 16'd25 : 16'd2)
                                  + {11'd0,leb_len};
                    state <= PREFIX;
                end
                PREFIX: if (retire) begin
                    prefix_bits <= {prefix_bits[191:0],8'd0};
                    phase <= phase + 1'b1;
                    if (phase == (out_key ? 24 : 1)) state <= SIZE;
                end
                SIZE: if (retire) begin
                    leb <= leb >> 7;
                    if (!more_size) begin
                        phase <= out_key ? 6 : 8;
                        state <= FRAME;
                    end
                end
                FRAME: if (retire) begin
                    frame_bits <= {frame_bits[63:0],8'd0};
                    phase <= phase - 1'b1;
                    if (phase == 0) state <= PAYLOAD;
                end
                PAYLOAD, FAIL: if (retire) begin
                    remaining <= remaining - 1'b1;
                    if (out_last) begin
                        next_hint <= out_abort ? 0 : hint + 1'b1;
                        count <= 0;
                        damaged <= 0;
                        state <= COLLECT;
                    end
                end
                default: state <= FAIL;
            endcase
        end
    end
endmodule
