`timescale 1ns/1ps

// Restricted AV1 tile with split 64x64/32x32 nodes and square 16x16
// luma coding blocks. Key uses DC on each plane. Inter uses identity
// GLOBALMV with LAST. Block x is relative to this tile.
module av1_fixed_tile #(
    parameter int TILE_WIDTH = 64,
    parameter string CDF_FILE = "",
    parameter int BYTE_ADDRESS_WIDTH = 13,
    parameter bit PACKED_ULTRARAM = 0,
    parameter bit NO_FLUSH_FAST_PATH = 0,
    parameter bit RETIRE_NO_FLUSH_AT_COMMIT = 0,
    parameter bit REUSE_BASE_SIGN_RECORD = 0
) (
    input logic clk, reset, coarse,
    input logic start_valid, keyframe,
    output logic start_ready,
    input logic [3:0] mv_in,
    input logic [5:0] cols,
    input logic block_valid, block_skip,
    output logic block_ready,
    input logic [10:0] block_x, block_y,
    input logic row_valid,
    output logic row_ready,
    output logic [1:0] plane,
    input logic [287:0] row_levels,
    output logic block_done,
    input logic finish,
    output logic finish_ready,
    output logic done, error,
    output logic byte_valid, byte_last,
    output logic [7:0] byte_data,
    input logic byte_ready
);
    localparam int BLOCK_COLS = TILE_WIDTH/16, CI = $clog2(BLOCK_COLS);
    localparam logic [9:0] MODE_PARTITION = 10'd512, MODE_BLOCK_SKIP = 10'd528,
        MODE_Y = 10'd529, MODE_UV = 10'd530, MODE_INTER = 10'd531, MODE_SINGLE_REF = 10'd532,
        MODE_NEWMV = 10'd538, MODE_GLOBALMV = 10'd541, MODE_KEY_TX = 10'd542, MODE_INTER_TX = 10'd543;
    typedef enum logic [3:0] { READY, PART64, PART32, PART16, SKIP, INTRA_Y,
        INTRA_UV, INTER_FLAG, REF_FIRST, REF_SECOND, REF_THIRD, NEWMV, GLOBALMV, COEFF, SKIP_DONE } state_t;
    state_t state;
    logic active, started, key, entropy_done, entropy_error;
    logic [10:0] x, y;
    logic [2:0] saved_context;
    logic [3:0] row_count;
    // Each entry carries coefficient presence and the sign of DC.
    logic [2:0] above_context [3][BLOCK_COLS], left_context [3][4];
    logic [2:0] above, left;
    logic tile_start_ready, tile_finish_ready, entropy_mode_ready, entropy_token_ready;
    logic luma_ready, luma_done, luma_valid, luma_gap;
    logic [2:0] luma_kind;
    logic [4:0] luma_context;
    logic [3:0] luma_symbol, luma_max;
    logic mode_valid;
    logic [9:0] mode_address;
    logic [3:0] mode_symbol, mode_max;
    wire luma_plane = plane == 0;
    wire [CI-1:0] col = CI'(x >> 4);
    wire [1:0] local_row = y[5:4];
    // AV1 skip_txfm contexts count skipped coding blocks above and
    // to the left. Boundary gating isolates prior rows, tiles and frames.
    logic skip_block;
    logic skip_above [BLOCK_COLS], skip_left [4];
    wire [1:0] skip_neighbors = {1'b0, y != 0 && skip_above[col]} +
                                {1'b0, x != 0 && skip_left[local_row]};
    wire [1:0] partition_ctx = {x != 0,y != 0};
    wire [1:0] neighbors = {1'b0,x != 0} + {1'b0,y != 0};
    wire [9:0] ref_address = MODE_SINGLE_REF + (neighbors == 0 ? 10'd0 : 10'd3);
    wire [3:0] skip_context = luma_plane ? 0 : 4'd7 + 4'(above[0]) + 4'(left[0]);
    wire [1:0] negative_neighbors = {1'b0,above[1]} + {1'b0,left[1]};
    wire [1:0] positive_neighbors = {1'b0,above[2]} + {1'b0,left[2]};
    wire [1:0] dc_context = negative_neighbors > positive_neighbors ? 2'd1 :
                            negative_neighbors < positive_neighbors ? 2'd2 : 2'd0;
    wire coefficient_done = luma_done;
    wire mv_valid,mv_last;
    wire [9:0] mv_addr;
    wire [3:0] mv_sym,mv_top;
    fpv_mv_syntax motion(
        .clk,.reset,.start(block_valid && block_ready && !key),
        .x(block_x[9:4]),.y(block_y[9:4]),.cols,.choice(mv_in),
        .ready(state==NEWMV && entropy_mode_ready), .valid(mv_valid),.last(mv_last),
        .addr(mv_addr),.sym(mv_sym),.top(mv_top));
    wire mode_fire = mode_valid && entropy_mode_ready;

    if (TILE_WIDTH < 64 || TILE_WIDTH % 64 != 0) begin
        initial $fatal(1,"Fixed AV1 tiles require whole superblock columns");
    end
    assign above = y != 0 ? above_context[plane][col] : 3'd0;
    assign left = x != 0 ? left_context[plane][local_row] : 3'd0;
    assign start_ready = !active && tile_start_ready;
    assign done = entropy_done && (!active || started);
    assign error = entropy_error && (!active || started);
    assign block_ready = !reset && active && state == READY && !finish;
    assign finish_ready = active && state == READY && tile_finish_ready;
    assign row_ready = !reset && state == COEFF && luma_ready;
    assign block_done = plane == 2 && ((state == COEFF && coefficient_done) || state == SKIP_DONE);

    always_comb begin
        mode_valid = 1;
        mode_address = 0;
        mode_symbol = 0;
        mode_max = 1;
        case (state)
            PART64, PART32, PART16: begin
                mode_address = MODE_PARTITION + (state == PART64 ? 10'd12 :
                    state == PART32 ? 10'd8 : 10'd4) + (state == PART16 ? 10'd0 : 10'(partition_ctx));
                mode_symbol = state == PART16 ? 4'd0 : 4'd3;
                mode_max = 9;
            end
            SKIP: begin
                case (skip_neighbors)
                    1: mode_address = 10'd544;
                    2: mode_address = 10'd545;
                    default: mode_address = MODE_BLOCK_SKIP;
                endcase
                mode_symbol = {3'b0,skip_block};
            end
            INTRA_Y: begin mode_address = MODE_Y; mode_max = 12; end
            INTRA_UV: begin mode_address = MODE_UV; mode_max = 13; end
            INTER_FLAG: begin mode_address = MODE_INTER; mode_symbol = 1; end
            REF_FIRST: mode_address = ref_address;
            REF_SECOND: mode_address = ref_address + 1'b1;
            REF_THIRD: mode_address = ref_address + 10'd2;
            NEWMV: begin
                mode_valid=mv_valid; mode_address=mv_addr; mode_symbol=mv_sym; mode_max=mv_top;
            end
            COEFF: begin
                mode_valid = luma_plane && luma_gap;
                mode_address = key ? MODE_KEY_TX : MODE_INTER_TX;
                mode_symbol = 1;
                mode_max = key ? 4'd4 : 4'd1;
            end
            default: mode_valid = 0;
        endcase
    end

    // Plane stays constant from the first accepted row through block_done.
    av1_dct_coeff_tokens #(.N(16)) coefficients (
        .clk, .reset, .chroma(!luma_plane), .row_valid(row_valid && state == COEFF),
        .row_ready(luma_ready), .row_levels, .skip_context, .dc_sign_context(dc_context),
        .tx_type_gap(luma_gap), .tx_type_done(mode_fire || !luma_plane),
        .token_valid(luma_valid), .token_ready(entropy_token_ready),
        .token_kind(luma_kind), .token_context(luma_context), .token_symbol(luma_symbol),
        .token_max(luma_max), .block_done(luma_done)
    );
    av1_residual_tile #(.CDF_FILE(CDF_FILE), .BYTE_ADDRESS_WIDTH(BYTE_ADDRESS_WIDTH),
        .PACKED_ULTRARAM(PACKED_ULTRARAM), .MODE_SYNTAX(1),
        .NO_FLUSH_FAST_PATH(NO_FLUSH_FAST_PATH),
        .RETIRE_NO_FLUSH_AT_COMMIT(RETIRE_NO_FLUSH_AT_COMMIT)) entropy (
        .coarse, .clk, .reset, .start_valid(start_valid && start_ready), .start_ready(tile_start_ready),
        .token_valid(state == COEFF && luma_valid), .token_ready(entropy_token_ready),
        .chroma(!luma_plane), .token_kind(luma_kind), .token_context(luma_context),
        .token_symbol(luma_symbol), .token_max(luma_max),
        .mode_valid, .mode_ready(entropy_mode_ready), .mode_address, .mode_symbol, .mode_max,
        .finish(finish && active && state == READY), .finish_ready(tile_finish_ready),
        .done(entropy_done), .error(entropy_error),
        .byte_valid, .byte_last, .byte_data, .byte_ready
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            active <= 0;
            started <= 0;
            state <= READY;
            plane <= 0;
        end else begin
            if (active && !entropy_done && !entropy_error) started <= 1;
            if (active && started && (entropy_done || entropy_error)) active <= 0;
            if (start_valid && start_ready) begin
                active <= 1;
                started <= 0;
                key <= keyframe;
            end
            case (state)
                READY: if (block_valid && block_ready) begin
                    skip_block <= !key && block_skip;
                    x <= block_x;
                    y <= block_y;
                    plane <= 0;
                    row_count <= 0;
                    saved_context <= 0;
                    if (block_x[5:0] == 0 && block_y[5:0] == 0) state <= PART64;
                    else if (block_x[4:0] == 0 && block_y[4:0] == 0) state <= PART32;
                    else state <= PART16;
                end
                PART64: if (mode_fire) state <= PART32;
                PART32: if (mode_fire) state <= PART16;
                PART16: if (mode_fire) state <= SKIP;
                SKIP: if (mode_fire) begin
                    skip_above[col] <= skip_block;
                    skip_left[local_row] <= skip_block;
                    state <= key ? INTRA_Y : INTER_FLAG;
                end
                INTRA_Y: if (mode_fire) state <= INTRA_UV;
                INTRA_UV: if (mode_fire) state <= COEFF;
                INTER_FLAG: if (mode_fire) state <= REF_FIRST;
                REF_FIRST: if (mode_fire) state <= REF_SECOND;
                REF_SECOND: if (mode_fire) state <= REF_THIRD;
                REF_THIRD: if (mode_fire) state <= NEWMV;
                NEWMV: if (mode_fire && mv_last) state <= skip_block ? SKIP_DONE : COEFF;
                // A skipped block still emits its reference and motion mode.
                // Retire empty Y/U/V coefficient contexts through the same
                // write port, one plane per clock. saved_context starts at 0.
                SKIP_DONE, COEFF: begin
                    if (row_valid && row_ready) begin
                        row_count <= row_count + 1'b1;
                        if (row_count == 0) begin
                            saved_context[1] <= row_levels[17];
                            saved_context[2] <= !row_levels[17] && row_levels[17:0] != 0;
                        end
                        if (|(row_levels[143:0]) || (luma_plane && |row_levels[287:144]))
                            saved_context[0] <= 1;
                    end
                    if (state == SKIP_DONE || coefficient_done) begin
                        above_context[plane][col] <= saved_context;
                        left_context[plane][local_row] <= saved_context;
                        row_count <= 0;
                        saved_context <= 0;
                        plane <= plane + 1'b1;
                        if (plane == 2) state <= READY;
                    end
                end
                default: state <= READY;
            endcase
        end
    end
endmodule
