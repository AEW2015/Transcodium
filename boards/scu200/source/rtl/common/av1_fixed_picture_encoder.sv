`timescale 1ns/1ps

// Fixed-mode two-tile encoder. Accepts coordinate-tagged I420 words and
// keeps source and reconstructed pictures behind the pitched DDR word port.
// Both coded dimensions must contain whole 16x16 blocks in this profile.
module av1_fixed_picture_encoder #(
    parameter int WIDTH = 128, HEIGHT = 64, TILE_SPLIT = 64,
    parameter int RENDER_HEIGHT = HEIGHT,
    parameter int Y_PITCH = 128, C_PITCH = 64,
    parameter int SLOT_STRIDE = 16384,
    parameter logic [63:0] BASE = 64'h84000000,
    parameter logic [7:0] QINDEX = 96,
    parameter int TILE_ADDRESS_WIDTH = 13,
    parameter bit PACKED_ULTRARAM = 0,
    parameter bit PARALLEL_TILES = 0,
    parameter bit PACKED_ROWS = 0,
    parameter bit PREFENCED_SOURCE = 0,
    parameter bit OVERLAP_INTER_PLANES = 0,
    parameter bit NO_FLUSH_FAST_PATH = 0,
    parameter bit RETIRE_NO_FLUSH_AT_COMMIT = 0,
    parameter bit REUSE_BASE_SIGN_RECORD = 0,
    parameter int COEFF_BLOCK_SLOTS = 2,
    parameter string CDF_FILE = ""
) (
    input logic clk, reset,
    input logic pixel_valid,
    output logic pixel_ready,
    input logic [1:0] pixel_plane,
    input logic [10:0] pixel_x, pixel_y,
    input logic [31:0] pixel_data,
    input logic source_valid, source_good,
    output logic source_ready, capture_open,
    input logic [63:0] prepared_source_base,
    input logic [14:0] round_dc, round_ac, quant_dc, quant_ac, dequant_dc, dequant_ac,

    output logic read_valid,
    input logic read_ready,
    output logic [63:0] read_address,
    input logic response_valid, response_error,
    output logic response_ready,
    input logic [31:0] response_word,
    input logic [127:0] response_source_pixels, response_reference_pixels,
    output logic write_valid, write_flush, read_invalidate,
    input logic write_ready, write_idle, memory_error,
    output logic [63:0] write_address,
    output logic [31:0] write_word,
    output logic [63:0] source_base, reference_base, reconstruction_base,
    output logic reference_valid,

    output logic byte_valid, byte_last, byte_keyframe,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic result_valid, result_good,
    input logic result_ready
);
    typedef enum logic [4:0] { WAIT_SOURCE, START_TILES, START_BLOCK, LOOKUP_EDGES,
        GET_EDGES, SUM_EDGES, ROUND_DC, START_PLANE, PROCESS_PLANE, RETURN_BLOCK, FINISH_TILES,
        WAIT_TILES, BEGIN_PACKET, OUTPUT_PREFIX, OUTPUT_PACKET, COMMIT, RETIRE, INTER_PLANES } state_t;
    state_t state;
    logic key, bad_block, good_packet, tile_block_finished, tile_abort;
    logic [1:0] plane;
    logic [7:0] dc_pixel;
    logic [9:0] north_groups[4], west_groups[4];
    logic [12:0] dc_sum;
    logic [2:0] dc_shift;
    logic dc_has_neighbors;

    logic block_valid, block_ready, block_done_ready, block_tile, last_in_picture;
    logic above_available, left_available;
    logic [10:0] block_x, block_y;
    logic encoded_ready, recon_ready;

    logic [1:0] tile_start_ready, tile_block_ready, tile_row_ready, tile_block_done;
    logic [1:0] tile_finish_ready, tile_done, tile_error;
    logic [1:0] tile_queue_ready, tile_queue_empty, tile_input_row_ready;
    logic [1:0][1:0] tile_plane;
    logic [1:0][TILE_ADDRESS_WIDTH:0] tile_size;
    logic [1:0][7:0] tile_data;
    logic [TILE_ADDRESS_WIDTH-1:0] tile_address;

    logic [2:0] edge_lookup_ready, edges_valid;
    logic [2:0][127:0] above_pixels, left_pixels;
    logic [1:0] worker_start_ready, worker_read_valid, worker_response_ready;
    logic [1:0] worker_write_valid, worker_level_valid, worker_result_valid, worker_result_good;
    logic [1:0] worker_rows_loaded, worker_level_last;
    logic [1:0] overlap_start_valid, overlap_write_ready, overlap_level_ready, overlap_result_ready;
    logic [1:0] overlap_chroma_plane;
    logic overlap_done, overlap_good, overlap_read_lane, overlap_write_lane, overlap_write_valid;
    logic overlap_level_lane, overlap_level_valid;
    logic [1:0][63:0] worker_read_address;
    logic [1:0][31:0] worker_word;
    logic [1:0][3:0] worker_col, worker_row;
    logic [1:0][287:0] worker_levels;
    logic [1:0][127:0] worker_bottom, worker_right;
    wire chroma = plane != 0;
    wire overlap_active = OVERLAP_INTER_PLANES && state == INTER_PLANES;
    wire start_inter = OVERLAP_INTER_PLANES && !key && block_valid && block_ready;
    wire read_lane = overlap_active ? overlap_read_lane : chroma;
    wire write_lane = overlap_active ? overlap_write_lane : chroma;
    wire level_lane = overlap_active ? overlap_level_lane : chroma;
    wire [1:0] uv_plane = overlap_active ? overlap_chroma_plane : plane;
    wire [10:0] uv_x = block_x >> 1, uv_y = block_y >> 1;
    wire [10:0] write_x = write_lane ? uv_x : block_x;
    wire [10:0] write_y = write_lane ? uv_y : block_y;
    wire [63:0] y_offset = 64'(block_y)*Y_PITCH + 64'(block_x);
    wire [63:0] uv_offset = 64'(Y_PITCH*HEIGHT) +
        (uv_plane == 2 ? 64'(C_PITCH*HEIGHT/2) : 64'd0) + 64'(uv_y)*C_PITCH + 64'(uv_x);
    wire level_ready = !bad_block && !(|tile_error) ?
        (PARALLEL_TILES ? tile_input_row_ready[block_tile] :
                         tile_row_ready[block_tile] && tile_plane[block_tile] == plane) : 1'b1;
    wire worker_done = state == PROCESS_PLANE && worker_result_valid[chroma];
    wire queue_level_valid = overlap_active ? overlap_level_valid :
         state == PROCESS_PLANE && worker_level_valid[chroma] && !bad_block && !(|tile_error);
    wire edge_commit = worker_done && worker_result_good[chroma] && !bad_block && !(|tile_error);
    wire block_reconstructed = PARALLEL_TILES || tile_block_finished ||
                               tile_block_done[block_tile] || bad_block || (|tile_error);
    wire block_return = state == RETURN_BLOCK && block_done_ready && block_reconstructed;
    wire store_rejected = result_valid && !result_good;
    wire abort_block = block_return && (bad_block || (|tile_error));
    wire abort_dispatch = PARALLEL_TILES && state == START_BLOCK && (|tile_error);
    wire tile_reset = reset || tile_abort;
    wire can_finish_tiles = (&tile_finish_ready) && (&tile_queue_empty);

    logic headers_valid, packet_ready, packet_reject, header_ready;
    logic [119:0] prefix;
    logic [4:0] prefix_length, prefix_index;
    logic [143:0] frame_header;
    logic [7:0] header_length, header_index;
    logic [2:0] tile_size_bytes;
    logic packet_valid, packet_last;
    logic [7:0] packet_data;

    if (WIDTH % 64 != 0 || HEIGHT % 16 != 0 || TILE_SPLIT % 64 != 0 || QINDEX == 0)
        initial $fatal(1,"Invalid fixed two-tile encode geometry or quantizer");
    if (OVERLAP_INTER_PLANES && (!PACKED_ROWS || !PARALLEL_TILES))
        initial $fatal(1,"Inter-plane overlap requires packed rows and tile queues");

    if (OVERLAP_INTER_PLANES) begin : overlap
        av1_inter_plane_schedule schedule (
            .clk, .reset, .start(start_inter), .cancel_block(|tile_error),
            .done(overlap_done), .good(overlap_good), .read_lane(overlap_read_lane),
            .write_lane(overlap_write_lane), .write_valid(overlap_write_valid), .write_ready(recon_ready),
            .level_lane(overlap_level_lane), .level_valid(overlap_level_valid), .level_ready(tile_input_row_ready[block_tile]),
            .worker_start_ready, .worker_start_valid(overlap_start_valid), .luma_rows_loaded(worker_rows_loaded[0]),
            .worker_write_valid, .worker_level_valid, .worker_level_last,
            .worker_write_ready(overlap_write_ready), .worker_level_ready(overlap_level_ready),
            .worker_result_valid, .worker_result_good, .worker_result_ready(overlap_result_ready),
            .chroma_plane(overlap_chroma_plane)
        );
    end else begin : sequential_planes
        assign {overlap_start_valid, overlap_write_ready, overlap_level_ready, overlap_result_ready,
                overlap_chroma_plane, overlap_done, overlap_good, overlap_read_lane, overlap_write_lane,
                overlap_write_valid, overlap_level_lane, overlap_level_valid} = '0;
    end

    function automatic logic [9:0] sum_four(input logic [31:0] pixels);
        logic [8:0] first_pair, second_pair;
        first_pair = {1'b0,pixels[7:0]} + {1'b0,pixels[15:8]};
        second_pair = {1'b0,pixels[23:16]} + {1'b0,pixels[31:24]};
        return {1'b0,first_pair} + {1'b0,second_pair};
    endfunction
    function automatic logic [11:0] sum_edge(input logic [9:0] a, b, c, d);
        logic [10:0] first_pair, second_pair;
        first_pair = {1'b0,a} + {1'b0,b};
        second_pair = {1'b0,c} + {1'b0,d};
        return {1'b0,first_pair} + {1'b0,second_pair};
    endfunction

    assign block_ready = state == START_BLOCK &&
                         (PARALLEL_TILES ? tile_queue_ready[block_tile] && !abort_dispatch :
                                           tile_block_ready[block_tile]);
    assign read_valid = (state == PROCESS_PLANE || overlap_active) && worker_read_valid[read_lane];
    assign read_address = worker_read_address[read_lane];
    assign response_ready = (state == PROCESS_PLANE || overlap_active) && worker_response_ready[read_lane];
    assign byte_valid = !reset && ((state == OUTPUT_PREFIX && !packet_reject) ||
                                  (state == OUTPUT_PACKET && packet_valid));
    assign byte_data = state == OUTPUT_PREFIX ? prefix[8*prefix_index+:8] : packet_data;
    assign byte_last = state == OUTPUT_PACKET && packet_last;
    assign byte_keyframe = key;

    av1_picture_store #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .TILE_SPLIT(TILE_SPLIT),
        .Y_PITCH(Y_PITCH), .C_PITCH(C_PITCH), .BASE(BASE), .SLOT_STRIDE(SLOT_STRIDE),
        .PARALLEL_TILES(PARALLEL_TILES), .PREFENCED_SOURCE(PREFENCED_SOURCE)) store (
        .clk, .reset, .capture_open, .pixel_valid, .pixel_ready, .pixel_plane, .pixel_x, .pixel_y,
        .pixel_data, .source_valid, .source_good, .source_ready, .prepared_source_base,
        .block_valid, .block_ready, .block_x, .block_y, .block_rows(), .block_tile,
        .first_in_tile(), .last_in_tile(), .last_in_picture, .above_available, .left_available,
        .tile_available(tile_queue_ready), .abort_picture(abort_dispatch),
        .block_done(state == RETURN_BLOCK && block_reconstructed),
        .block_good(!bad_block && !(|tile_error)), .block_done_ready, .reference_valid,
        .source_base, .reference_base, .reconstruction_base,
        .recon_valid(overlap_active ? overlap_write_valid : state == PROCESS_PLANE && worker_write_valid[chroma]),
        .recon_ready, .recon_plane(write_lane ? uv_plane : 2'd0),
        .recon_x(write_x + 11'(worker_col[write_lane])), .recon_y(write_y + 11'(worker_row[write_lane])),
        .recon_data(worker_word[write_lane]), .encoded_valid(state == COMMIT),
        .encoded_good(good_packet), .encoded_ready, .result_valid, .result_good, .result_ready,
        .write_valid, .write_flush, .read_invalidate, .write_ready, .write_idle, .memory_error,
        .write_address, .write_word
    );

    for (genvar p=0; p<3; p++) begin : edges
        localparam int N = p == 0 ? 16 : 8;
        if (p != 0) begin
            assign above_pixels[p][127:64] = 0;
            assign left_pixels[p][127:64] = 0;
        end
        if (PARALLEL_TILES) begin : independent
            logic [1:0] local_ready, local_valid;
            logic [1:0][8*N-1:0] local_above, local_left;
            assign edge_lookup_ready[p] = local_ready[block_tile];
            assign edges_valid[p] = local_valid[block_tile];
            assign above_pixels[p][8*N-1:0] = local_above[block_tile];
            assign left_pixels[p][8*N-1:0] = local_left[block_tile];
            for (genvar t=0; t<2; t++) begin : tile
                localparam int START_X = t == 0 ? 0 : TILE_SPLIT;
                av1_intra_edges #(.N(N), .WIDTH(t == 0 ? TILE_SPLIT : WIDTH-TILE_SPLIT)) cache (
                    .clk, .reset, .commit_valid(edge_commit && plane == 2'(p) && block_tile == 1'(t)),
                    .commit_x(block_x - 11'(START_X)), .commit_y(block_y),
                    .bottom_pixels(worker_bottom[p != 0][8*N-1:0]),
                    .right_pixels(worker_right[p != 0][8*N-1:0]),
                    .lookup_valid(state == LOOKUP_EDGES && plane == 2'(p) && block_tile == 1'(t)),
                    .lookup_ready(local_ready[t]), .lookup_x(block_x - 11'(START_X)), .lookup_y(block_y),
                    .above_available, .left_available,
                    .edges_valid(local_valid[t]), .edges_ready(state == GET_EDGES && plane == 2'(p) &&
                                                             block_tile == 1'(t)),
                    .above_pixels(local_above[t]), .left_pixels(local_left[t])
                );
            end
        end else begin : shared
            av1_intra_edges #(.N(N), .WIDTH(WIDTH)) cache (
                .clk, .reset, .commit_valid(edge_commit && plane == 2'(p)),
                .commit_x(block_x), .commit_y(block_y),
                .bottom_pixels(worker_bottom[p != 0][8*N-1:0]),
                .right_pixels(worker_right[p != 0][8*N-1:0]),
                .lookup_valid(state == LOOKUP_EDGES && plane == 2'(p)), .lookup_ready(edge_lookup_ready[p]),
                .lookup_x(block_x), .lookup_y(block_y), .above_available, .left_available,
                .edges_valid(edges_valid[p]), .edges_ready(state == GET_EDGES && plane == 2'(p)),
                .above_pixels(above_pixels[p][8*N-1:0]), .left_pixels(left_pixels[p][8*N-1:0])
            );
        end
    end
    for (genvar c=0; c<2; c++) begin : transforms
        localparam int N = c == 0 ? 16 : 8;
        wire [63:0] offset = c == 0 ? y_offset : uv_offset;
        wire [$clog2(N)-1:0] level_row;
        assign worker_level_last[c] = &level_row;
        if (c != 0) begin
            assign worker_levels[c][287:144] = 0;
            assign worker_bottom[c][127:64] = 0;
            assign worker_right[c][127:64] = 0;
        end
        av1_block_recon_ddr #(.N(N), .PACKED_ROWS(PACKED_ROWS)) worker (
            .clk, .reset, .start_valid(overlap_active ? overlap_start_valid[c] :
                                                    state == START_PLANE && chroma == 1'(c)),
            .start_ready(worker_start_ready[c]), .source_address(source_base + offset),
            .reference_address(reference_base + offset),
            .destination_address(reconstruction_base + offset), .pitch(c == 0 ? 16'(Y_PITCH) : 16'(C_PITCH)),
            .visible_rows(($clog2(N)+1)'(N)), .inter(!key), .dc_pixel,
            .round_dc, .round_ac, .quant_dc, .quant_ac, .dequant_dc, .dequant_ac,
            .read_valid(worker_read_valid[c]), .read_ready(read_ready && read_lane == 1'(c)),
            .read_address(worker_read_address[c]),
            .response_valid(response_valid && read_lane == 1'(c)), .response_error,
            .response_ready(worker_response_ready[c]), .response_word,
            .response_source_pixels, .response_reference_pixels,
            .write_valid(worker_write_valid[c]), .write_ready(overlap_active ? overlap_write_ready[c] :
                                                                       recon_ready && chroma == 1'(c)),
            .write_address(), .write_word(worker_word[c]), .write_col(worker_col[c]), .write_row(worker_row[c]),
            .level_valid(worker_level_valid[c]), .level_ready(overlap_active ? overlap_level_ready[c] :
                                                                       level_ready && chroma == 1'(c)),
            .level_row, .level_values(worker_levels[c][18*N-1:0]), .input_rows_done(worker_rows_loaded[c]),
            .result_valid(worker_result_valid[c]), .result_good(worker_result_good[c]),
            .result_ready(overlap_active ? overlap_result_ready[c] : worker_done && chroma == 1'(c)),
            .bottom_pixels(worker_bottom[c][8*N-1:0]), .right_pixels(worker_right[c][8*N-1:0])
        );
    end
    for (genvar t=0; t<2; t++) begin : tiles
        localparam int START_X = t == 0 ? 0 : TILE_SPLIT;
        logic syntax_block_valid, syntax_row_valid;
        logic [10:0] syntax_block_x, syntax_block_y;
        logic [287:0] syntax_row;
        if (PARALLEL_TILES) begin : queued
            av1_tile_coeff_queue #(.BLOCK_SLOTS(COEFF_BLOCK_SLOTS)) queue (
                .clk, .reset(tile_reset), .in_block_ready(tile_queue_ready[t]),
                .in_block_valid(block_valid && block_ready && block_tile == 1'(t)),
                .in_block_x(block_x - 11'(START_X)), .in_block_y(block_y),
                .in_row_valid(queue_level_valid && block_tile == 1'(t)),
                .in_row_ready(tile_input_row_ready[t]), .in_row(worker_levels[level_lane]),
                .commit(block_return && !abort_block && block_tile == 1'(t)),
                .out_block_valid(syntax_block_valid), .out_block_ready(tile_block_ready[t]),
                .out_block_x(syntax_block_x), .out_block_y(syntax_block_y),
                .out_row_valid(syntax_row_valid), .out_row_ready(tile_row_ready[t]),
                .out_row(syntax_row), .retire(tile_block_done[t]), .empty(tile_queue_empty[t])
            );
        end else begin : direct
            assign tile_queue_ready[t] = 1;
            assign tile_queue_empty[t] = 1;
            assign tile_input_row_ready[t] = 0;
            assign syntax_block_valid = state == START_BLOCK && block_valid && block_tile == 1'(t);
            assign syntax_block_x = block_x - 11'(START_X);
            assign syntax_block_y = block_y;
            assign syntax_row_valid = state == PROCESS_PLANE && block_tile == 1'(t) &&
                                      tile_plane[t] == plane && worker_level_valid[chroma] && !bad_block;
            assign syntax_row = worker_levels[chroma];
        end
        av1_fixed_tile #(.TILE_WIDTH(t == 0 ? TILE_SPLIT : WIDTH-TILE_SPLIT), .CDF_FILE(CDF_FILE),
            .BYTE_ADDRESS_WIDTH(TILE_ADDRESS_WIDTH), .PACKED_ULTRARAM(PACKED_ULTRARAM),
            .NO_FLUSH_FAST_PATH(NO_FLUSH_FAST_PATH),
            .RETIRE_NO_FLUSH_AT_COMMIT(RETIRE_NO_FLUSH_AT_COMMIT),
            .REUSE_BASE_SIGN_RECORD(REUSE_BASE_SIGN_RECORD)) syntax (
            .clk, .reset(tile_reset), .start_valid(state == START_TILES && (&tile_start_ready)),
            .keyframe(key), .start_ready(tile_start_ready[t]),
            .block_valid(syntax_block_valid),
            .block_ready(tile_block_ready[t]), .block_x(syntax_block_x), .block_y(syntax_block_y),
            .row_valid(syntax_row_valid),
            .row_ready(tile_row_ready[t]), .plane(tile_plane[t]), .row_levels(syntax_row),
            .block_done(tile_block_done[t]), .finish(state == FINISH_TILES && can_finish_tiles),
            .finish_ready(tile_finish_ready[t]), .done(tile_done[t]), .error(tile_error[t]),
            .read_address(tile_address), .read_data(tile_data[t]), .size(tile_size[t])
        );
    end

    av1_hd_headers #(.WIDTH(WIDTH), .HEIGHT(HEIGHT), .TILE_SPLIT(TILE_SPLIT),
        .RENDER_HEIGHT(RENDER_HEIGHT)) headers (
        .keyframe(key), .base_qindex(QINDEX), .valid(headers_valid), .prefix, .prefix_length,
        .frame_header, .frame_header_length(header_length), .tile_size_bytes
    );
    av1_frame_packet #(.TILE_ADDRESS_WIDTH(TILE_ADDRESS_WIDTH)) packet (
        .clk, .reset, .submit_valid(state == BEGIN_PACKET && headers_valid && encoded_ready),
        .submit_ready(packet_ready),
        .header_bytes(header_length), .tile_size_bytes, .tile_bytes(tile_size),
        .header_valid(state == OUTPUT_PACKET && header_index < header_length),
        .header_ready, .header_data(frame_header[8*header_index+:8]),
        .tile_address, .tile_data, .byte_valid(packet_valid), .byte_last(packet_last),
        .byte_data(packet_data), .byte_ready(byte_ready && state == OUTPUT_PACKET), .reject(packet_reject)
    );

    // Tile handshakes contribute to the abort decision. Sample it before
    // it can reset the syntax and token logic that drives those handshakes.
    always_ff @(posedge clk) begin
        if (reset) tile_abort <= 0;
        else tile_abort <= store_rejected || abort_block || abort_dispatch;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= WAIT_SOURCE;
            tile_block_finished <= 0;
        end else if (store_rejected) begin
            state <= result_ready ? WAIT_SOURCE : RETIRE;
            tile_block_finished <= 0;
        end else begin
            if (tile_block_done[block_tile]) tile_block_finished <= 1;
            case (state)
                WAIT_SOURCE: if (block_valid) begin
                    key <= !reference_valid;
                    good_packet <= 0;
                    state <= START_TILES;
                end
                START_TILES: if (&tile_start_ready) state <= START_BLOCK;
                START_BLOCK: if (abort_dispatch) state <= RETIRE;
                else if (block_valid && block_ready) begin
                    plane <= 0;
                    bad_block <= 0;
                    tile_block_finished <= 0;
                    state <= start_inter ? INTER_PLANES : LOOKUP_EDGES;
                end
                LOOKUP_EDGES: if (edge_lookup_ready[plane]) state <= GET_EDGES;
                GET_EDGES: if (edges_valid[plane]) begin
                    for (int i=0; i<4; i++) begin
                        north_groups[i] <= above_available ? sum_four(above_pixels[plane][32*i+:32]) : 0;
                        west_groups[i] <= left_available ? sum_four(left_pixels[plane][32*i+:32]) : 0;
                    end
                    dc_shift <= (chroma ? 3'd3 : 3'd4) + 3'(above_available && left_available);
                    dc_has_neighbors <= above_available || left_available;
                    state <= SUM_EDGES;
                end
                SUM_EDGES: begin
                    dc_sum <= {1'b0,sum_edge(north_groups[0],north_groups[1],north_groups[2],north_groups[3])} +
                              {1'b0,sum_edge(west_groups[0],west_groups[1],west_groups[2],west_groups[3])};
                    state <= ROUND_DC;
                end
                ROUND_DC: begin
                    dc_pixel <= dc_has_neighbors ? 8'((dc_sum + (13'd1 << (dc_shift-1'b1))) >> dc_shift) : 8'd128;
                    state <= START_PLANE;
                end
                START_PLANE: if (worker_start_ready[chroma]) state <= PROCESS_PLANE;
                PROCESS_PLANE: begin
                    if (|tile_error) bad_block <= 1;
                    if (worker_done) begin
                        if (!worker_result_good[chroma] || bad_block || (|tile_error)) begin
                            bad_block <= 1;
                            state <= RETURN_BLOCK;
                        end else if (plane == 2) state <= RETURN_BLOCK;
                        else begin
                            plane <= plane + 1'b1;
                            state <= LOOKUP_EDGES;
                        end
                    end
                end
                INTER_PLANES: if (overlap_done) begin
                    bad_block <= !overlap_good;
                    state <= RETURN_BLOCK;
                end
                RETURN_BLOCK: if (block_return) begin
                    if (abort_block) state <= RETIRE;
                    else state <= last_in_picture ? FINISH_TILES : START_BLOCK;
                end
                FINISH_TILES: if (can_finish_tiles) state <= WAIT_TILES;
                              else if (|tile_error) state <= COMMIT;
                WAIT_TILES: if (|tile_error) state <= COMMIT;
                            else if (&tile_done) state <= BEGIN_PACKET;
                BEGIN_PACKET: if (!headers_valid) state <= COMMIT;
                              else if (packet_ready && encoded_ready) begin
                                  prefix_index <= 0;
                                  header_index <= 0;
                                  state <= OUTPUT_PREFIX;
                              end
                OUTPUT_PREFIX: if (packet_reject) state <= COMMIT;
                               else if (byte_valid && byte_ready) begin
                                   prefix_index <= prefix_index + 1'b1;
                                   if (prefix_index + 1'b1 == prefix_length) state <= OUTPUT_PACKET;
                               end
                OUTPUT_PACKET: begin
                    if (header_ready && header_index < header_length)
                        header_index <= header_index + 1'b1;
                    if (packet_last && byte_ready) begin
                        good_packet <= 1;
                        state <= COMMIT;
                    end
                end
                COMMIT: if (encoded_ready) state <= RETIRE;
                RETIRE: if (result_valid && result_ready) state <= WAIT_SOURCE;
                default: state <= WAIT_SOURCE;
            endcase
        end
    end
endmodule
