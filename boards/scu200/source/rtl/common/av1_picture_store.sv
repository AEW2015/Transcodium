`timescale 1ns/1ps

// Stages one scaled I420 picture, walks 16x16 luma positions in superblock
// order, and publishes LAST only after the encoder accepts the complete picture.
// The word interfaces connect to pitched_word_ddr in the codec clock domain.
module av1_picture_store #(
    parameter int WIDTH = 1920, HEIGHT = 1080, TILE_SPLIT = 1024,
    parameter int Y_PITCH = 2048, C_PITCH = 1024,
    parameter logic [63:0] BASE = 64'h84000000,
    parameter int SLOT_STRIDE = 4*1024*1024,
    parameter bit PARALLEL_TILES = 0,
    parameter bit PREFENCED_SOURCE = 0
) (
    input logic clk, reset,
    output logic capture_open,
    input logic pixel_valid,
    output logic pixel_ready,
    input logic [1:0] pixel_plane,
    input logic [10:0] pixel_x, pixel_y,
    input logic [31:0] pixel_data,
    input logic source_valid, source_good,
    output logic source_ready,
    // An external capture engine owns the writes and their fence in prepared-source mode.
    input logic [63:0] prepared_source_base,

    output logic block_valid,
    input logic block_ready,
    output logic [10:0] block_x, block_y,
    output logic [4:0] block_rows,
    output logic block_tile, first_in_tile, last_in_tile, last_in_picture,
    output logic above_available, left_available,
    input logic block_done, block_good,
    output logic block_done_ready,
    input logic [1:0] tile_available,
    input logic abort_picture,
    output logic reference_valid,
    output logic [63:0] source_base, reference_base, reconstruction_base,

    input logic recon_valid,
    output logic recon_ready,
    input logic [1:0] recon_plane,
    input logic [10:0] recon_x, recon_y,
    input logic [31:0] recon_data,
    input logic encoded_valid, encoded_good,
    output logic encoded_ready,
    output logic result_valid, result_good,
    input logic result_ready,

    output logic write_valid, write_flush, read_invalidate,
    input logic write_ready, write_idle, memory_error,
    output logic [63:0] write_address,
    output logic [31:0] write_word
);
    typedef enum logic [2:0] { CAPTURE, SOURCE_FLUSH, SELECT, PROCESS,
                              RECON_FLUSH, COMMIT, RESULT } state_t;
    state_t state;
    localparam int LUMA_WORDS = WIDTH * HEIGHT / 4;
    localparam int CHROMA_WORDS = LUMA_WORDS / 4;
    localparam int CW = $clog2(LUMA_WORDS + 1);
    localparam int U_OFFSET = Y_PITCH * HEIGHT;
    localparam int V_OFFSET = U_OFFSET + C_PITCH * (HEIGHT / 2);
    localparam int LAST_ROW = ((HEIGHT - 1) / 16) * 16;
    logic [CW-1:0] plane_words [3];
    logic [63:0] source_base_q;
    logic write_invalid, source_accepted, recon_failed, ref_bank;
    logic preferred_tile, active_tile, offer_held;
    logic [1:0] tile_finished;
    logic [10:0] super_x [2], super_y [2];
    logic [3:0] subblock [2];

    if (WIDTH < 80 || WIDTH > 2048 || WIDTH % 16 != 0 || HEIGHT < 2 || HEIGHT > 2048 ||
        HEIGHT % 2 != 0 || TILE_SPLIT < 64 || TILE_SPLIT % 64 != 0 ||
        TILE_SPLIT >= WIDTH || Y_PITCH < WIDTH || C_PITCH < WIDTH/2 ||
        Y_PITCH % 32 != 0 || C_PITCH % 32 != 0 || BASE[11:0] != 0 ||
        SLOT_STRIDE % 4096 != 0 || SLOT_STRIDE < V_OFFSET + C_PITCH * (HEIGHT/2)) begin
        initial $fatal(1, "Invalid AV1 picture store geometry");
    end

    wire writing_source = !PREFENCED_SOURCE && state == CAPTURE;
    wire output_word = writing_source ? pixel_valid : (state == PROCESS && recon_valid);
    wire [1:0] plane = writing_source ? pixel_plane : recon_plane;
    wire [10:0] word_x = writing_source ? pixel_x : recon_x;
    wire [10:0] word_y = writing_source ? pixel_y : recon_y;
    wire luma = plane == 0;
    wire [CW-1:0] plane_limit = luma ? CW'(LUMA_WORDS) : CW'(CHROMA_WORDS);
    wire [10:0] component_x = luma ? block_x : block_x >> 1;
    wire [10:0] component_y = luma ? block_y : block_y >> 1;
    wire [11:0] component_size = luma ? 12'd16 : 12'd8;
    wire coordinates_ok = plane < 3 && word_x[1:0] == 0 &&
                          int'(word_x) < (luma ? WIDTH : WIDTH/2) &&
                          int'(word_y) < (luma ? HEIGHT : HEIGHT/2);
    wire inside_block = word_x >= component_x && word_y >= component_y &&
                        {1'b0,word_x} < {1'b0,component_x} + component_size &&
                        {1'b0,word_y} < {1'b0,component_y} + component_size;
    wire word_ok = coordinates_ok && plane_words[plane] < plane_limit &&
                   (writing_source || inside_block);
    wire accept_word = !reset && output_word && (!word_ok || write_ready);
    wire full_picture = plane_words[0] == CW'(LUMA_WORDS) &&
                        plane_words[1] == CW'(CHROMA_WORDS) &&
                        plane_words[2] == CW'(CHROMA_WORDS);

    wire [1:0] selectable = ~tile_finished & (PARALLEL_TILES ? tile_available : 2'b11);
    wire select_tile = PARALLEL_TILES && offer_held ? active_tile :
                       PARALLEL_TILES && !selectable[preferred_tile] ? !preferred_tile : preferred_tile;
    wire tile = state == SELECT ? select_tile : active_tile;
    wire has_candidate = (PARALLEL_TILES && offer_held) || selectable[tile];
    wire [10:0] tile_begin = tile ? 11'(TILE_SPLIT) : 11'd0;
    wire [10:0] tile_last_x = tile ? 11'(WIDTH-16) : 11'(TILE_SPLIT-16);
    wire position_visible = block_x <= tile_last_x && block_y <= 11'(LAST_ROW);
    wire block_fire = block_done && block_done_ready;

    assign source_base = PREFENCED_SOURCE ? source_base_q : BASE;
    assign reference_base = BASE + (ref_bank ? 64'(2*SLOT_STRIDE) : 64'(SLOT_STRIDE));
    assign reconstruction_base = BASE + (ref_bank ? 64'(SLOT_STRIDE) : 64'(2*SLOT_STRIDE));
    assign write_address = (writing_source ? source_base : reconstruction_base) +
                           (luma ? 64'(word_y) * Y_PITCH :
                            64'(word_y) * C_PITCH + (plane == 1 ? U_OFFSET : V_OFFSET)) +
                           64'(word_x);
    assign write_word = writing_source ? pixel_data : recon_data;
    assign write_valid = !reset && output_word && word_ok;
    assign write_flush = !reset && (state == SOURCE_FLUSH || state == RECON_FLUSH);
    assign read_invalidate = !reset && state == SOURCE_FLUSH && write_idle;
    assign capture_open = !reset && writing_source;
    assign pixel_ready = capture_open && (!word_ok || write_ready);
    assign source_ready = !reset && state == CAPTURE && (PREFENCED_SOURCE || !pixel_valid);
    assign recon_ready = !reset && state == PROCESS && (!word_ok || write_ready);
    assign block_done_ready = !reset && state == PROCESS && !recon_valid;
    assign encoded_ready = !reset && state == COMMIT;
    assign result_valid = !reset && state == RESULT;

    // Both transform sizes share one 16x16 luma position. Interleave the
    // quadrant bits so the encoder can walk the same order as AV1 partitions.
    assign block_x = super_x[tile] + {5'b0,subblock[tile][2],subblock[tile][0],4'b0};
    assign block_y = super_y[tile] + {5'b0,subblock[tile][3],subblock[tile][1],4'b0};
    assign block_rows = int'(block_y) + 16 > HEIGHT ? 5'(HEIGHT - int'(block_y)) : 5'd16;
    assign block_tile = tile;
    assign first_in_tile = block_x == tile_begin && block_y == 0;
    assign last_in_tile = block_x == tile_last_x && block_y == 11'(LAST_ROW);
    assign last_in_picture = tile_finished[!tile] && last_in_tile;
    assign above_available = block_y != 0;
    assign left_available = block_x != tile_begin;
    assign block_valid = !reset && state == SELECT && has_candidate && position_visible &&
                         !(PARALLEL_TILES && abort_picture);

    task automatic next_position;
        if (&subblock[tile]) begin
            subblock[tile] <= 0;
            if ({1'b0,super_x[tile]} + 12'd64 > {1'b0,tile_last_x}) begin
                super_x[tile] <= tile_begin;
                super_y[tile] <= super_y[tile] + 11'd64;
            end else super_x[tile] <= super_x[tile] + 11'd64;
            if (PARALLEL_TILES) preferred_tile <= !tile;
        end else subblock[tile] <= subblock[tile] + 1'b1;
    endtask

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= CAPTURE;
            plane_words[0] <= 0;
            plane_words[1] <= 0;
            plane_words[2] <= 0;
            if (PREFENCED_SOURCE) source_base_q <= BASE;
            write_invalid <= 0;
            reference_valid <= 0;
            ref_bank <= 0;
            result_good <= 0;
        end else begin
            if (accept_word) begin
                if (word_ok) plane_words[plane] <= plane_words[plane] + 1'b1;
                else write_invalid <= 1;
            end
            case (state)
                CAPTURE: if (source_valid && source_ready) begin
                    if (PREFENCED_SOURCE) begin
                        source_base_q <= prepared_source_base;
                        source_accepted <= source_good;
                    end else source_accepted <= source_good && full_picture && !write_invalid;
                    state <= SOURCE_FLUSH;
                end
                SOURCE_FLUSH: if (write_idle) begin
                    result_good <= 0;
                    plane_words[0] <= 0;
                    plane_words[1] <= 0;
                    plane_words[2] <= 0;
                    write_invalid <= 0;
                    recon_failed <= 0;
                    preferred_tile <= 0;
                    active_tile <= 0;
                    offer_held <= 0;
                    tile_finished <= 0;
                    super_x[0] <= 0;
                    super_x[1] <= 11'(TILE_SPLIT);
                    super_y[0] <= 0;
                    super_y[1] <= 0;
                    subblock[0] <= 0;
                    subblock[1] <= 0;
                    state <= source_accepted && !memory_error ? SELECT : RESULT;
                end
                SELECT: if (PARALLEL_TILES && abort_picture) begin
                            recon_failed <= 1;
                            state <= RECON_FLUSH;
                        end else if (has_candidate) begin
                            if (!position_visible) next_position();
                            else begin
                                // Keep the offered coordinates stable if either available credit changes.
                                active_tile <= tile;
                                if (PARALLEL_TILES) offer_held <= !block_ready;
                                if (block_ready) state <= PROCESS;
                            end
                        end
                PROCESS: if (block_fire) begin
                    if (!block_good || write_invalid || memory_error || last_in_picture) begin
                        recon_failed <= !block_good || write_invalid || !full_picture || memory_error;
                        state <= RECON_FLUSH;
                    end else begin
                        if (last_in_tile) begin
                            tile_finished[tile] <= 1;
                            preferred_tile <= !tile;
                        end else next_position();
                        state <= SELECT;
                    end
                end
                RECON_FLUSH: if (write_idle)
                    state <= recon_failed || memory_error ? RESULT : COMMIT;
                COMMIT: if (encoded_valid) begin
                    result_good <= encoded_good && !memory_error;
                    if (encoded_good && !memory_error) begin
                        reference_valid <= 1;
                        ref_bank <= !ref_bank;
                    end
                    state <= RESULT;
                end
                RESULT: if (result_ready) begin
                    plane_words[0] <= 0;
                    plane_words[1] <= 0;
                    plane_words[2] <= 0;
                    write_invalid <= 0;
                    state <= CAPTURE;
                end
                default: state <= CAPTURE;
            endcase
        end
    end
endmodule
