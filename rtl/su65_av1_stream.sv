`timescale 1ns/1ps
// One Q80 keyframe followed by non-refreshing inter pictures.
// Input is the imx477_av1_source word interface. Hold the verdict and
// metadata until source_ready. Outgoing data is one AV1 entropy tile.
// A last+abort beat carries no byte and invalidates the entire open tile.
module su65_av1_stream #(
    parameter int KEY_PERIOD=120, ANCHOR_WORDS=28*2048,
    parameter int STREAM=0,
    parameter int WIDTH=1920, HEIGHT=1088,
    parameter bit RATE_ENABLE=0,
    parameter logic [19:0] RATE_TILE_BUDGET =
        STREAM == 0 ? 20'd32200 : STREAM == 1 ? 20'd24000 :
        STREAM == 2 ? 20'd16100 : 20'd8100
) (
    input logic coarse,
    output logic byte_key,
    input logic clk, reset, active_event,
    output logic f_request, f_row, i_request,
    input logic f_ready, f_out, i_ready, i_out, q_out,
    output logic signed [17:0] f_data [0:15], i_data [0:15],
    input logic signed [17:0] f_result [0:15], i_result [0:15],
    input logic signed [17:0] q_level [0:7], q_dequant [0:7],
    output logic [8:0] q_cutoff [0:7],
    output logic q_dc,
    input logic invalid,complete,available,row_valid,
    input logic [127:0] pixels,
    output logic start,
    output logic [1:0] plane,
    output wire [10:0] block_x, block_y,
    input logic source_valid, source_good,
    output logic source_ready,
    output logic byte_valid, byte_first, byte_last, byte_abort,
    output logic [7:0] byte_data,
    input logic byte_ready,
    input logic rate_budget_valid, rate_force_minimal,
    input logic [19:0] rate_tile_budget
);
    typedef enum logic [3:0] {START_TILE, SELECT_BLOCK, LOOKUP, ADD_DC, ROUND_DC,
        START_PLANE, TRANSFORM, COMMIT, DRAIN, FINISH} state_t;
    state_t state;

    logic [4:0] sb_x, sb_y;
    logic [3:0] sub;

    // AV1 recursively splits 64x64 into four quadrants, then 16x16.
    assign block_x = {sb_x,sub[2],sub[0],4'b0};
    assign block_y = {sb_y,sub[3],sub[1],4'b0};
    wire end_strip = sb_x == 5'(WIDTH/64-1) && &sub;


    wire tile_start_ready, tile_error, tile_finish_ready;
    wire worker_ready, worker_done, coeff_valid, coeff_ready;
    wire [287:0] levels;
    wire [11:0] bottom_sum, right_sum;
    wire queue_ready, queue_empty, queued, syntax_ready, token_valid, token_ready, retire;
    wire [10:0] syntax_x, syntax_y;
    wire [287:0] syntax_row;
    wire tile_valid, tile_last;
    wire [7:0] tile_byte;

    logic discard, sent;
    wire output_free = !byte_valid || byte_ready;
    wire accept_last = byte_valid && byte_ready && byte_last;
    assign source_ready = !reset && accept_last;
    wire clear = reset || accept_last;
    wire pipe_reset = clear || discard;
    wire failed = discard || invalid || tile_error ||
                  (source_valid && (!source_good || !complete));
    wire anchor_ready, cache_busy;
    wire dispatch = state == SELECT_BLOCK && available && anchor_ready;
    assign start = state == START_PLANE && worker_ready;

    // Only the bottom and right edge sums survive a block. Position zero
    // masks old RAM contents on every new picture and superblock row.
    (* ram_style = "block", syn_ramstyle="block_ram" *) logic [11:0] north [0:511];
    (* ram_style = "distributed" *) logic [11:0] west [0:15];
    wire [8:0] top_slot = {plane,block_x[10:4]};
    wire [3:0] side_slot = {plane,block_y[5:4]};
    logic [11:0] above_sum, left_sum;
    logic [12:0] dc_sum;
    logic [2:0] dc_shift;
    logic [7:0] dc_pixel;
    wire chroma = plane != 0;
    always_ff @(posedge clk) begin
        if (state == TRANSFORM && worker_done) begin
            north[top_slot] <= bottom_sum;
            west[side_slot] <= right_sum;
        end
        if (state == LOOKUP) begin
            above_sum <= block_y == 0 ? 0 : north[top_slot];
            left_sum <= block_x == 0 ? 0 : west[side_slot];
        end
        if (state == ADD_DC) begin
            dc_sum <= {1'b0,above_sum} + {1'b0,left_sum};
            dc_shift <= (chroma ? 3'd3 : 3'd4) + 3'(block_x != 0 && block_y != 0);
        end
        if (state == ROUND_DC)
            dc_pixel <= block_x == 0 && block_y == 0 ? 8'd128 :
                        8'((dc_sum + (13'd1 << (dc_shift-1'b1))) >> dc_shift);
    end

    wire [359:0] reference_levels;
    wire [7:0] worker_dc;
    wire early_key, block_changed;
    // Intra profile. No reference cache or cross-frame dependencies.
    assign byte_key=1;
    assign anchor_ready=1;
    assign cache_busy=0;
    assign worker_dc=dc_pixel;
    assign reference_levels=0;
    wire [3:0] rate_diagonal;
    if (RATE_ENABLE) begin : rate
        wire [3:0] next_diagonal;
        logic [3:0] block_diagonal;
        wire take_block = dispatch && queue_ready;

        av1_rate_control #(.PROFILE(STREAM), .STEP_OVERRIDE(
            (32*RATE_TILE_BUDGET)/(WIDTH*HEIGHT/256))) controller (
            .clk, .reset(pipe_reset),
            .frame_start(state == START_TILE && tile_start_ready),
            .enable(1'b1), .keyframe(byte_key), .force_minimal(rate_force_minimal),
            .tile_budget(rate_budget_valid ? rate_tile_budget : RATE_TILE_BUDGET),
            .block_dispatch(take_block), .block_last(end_strip && sb_y == 5'(HEIGHT/64-1)),
            .byte_transfer(tile_valid && output_free && !failed),
            .rate_diagonal(next_diagonal)
        );
        always_ff @(posedge clk) begin
            if (pipe_reset) block_diagonal <= 4'd7;
            else if (take_block) block_diagonal <= next_diagonal;
        end
        assign rate_diagonal = block_diagonal;
    end else begin : full_quality
        assign rate_diagonal = 4'd7;
    end

    su65_anchor_worker #(.QINDEX(STREAM==0 ? 96 : STREAM==2 ? 112 : 120), .STREAM_ID(STREAM)) worker (.coarse,.f_request,.f_row,.i_request,.f_ready,.f_out,.i_ready,.i_out,.q_out,.f_data,.i_data,.f_result,.i_result,.q_level,.q_dequant,.q_cutoff,.q_dc,.active_event, .changed(block_changed),
        .clk, .reset(pipe_reset), .start_valid(start), .start_ready(worker_ready),
        .chroma, .dc_pixel(worker_dc), .inter(!byte_key), .rate_diagonal,
        .reference_levels, .row_valid, .pixels, .level_valid(coeff_valid),
        .level_ready(coeff_ready), .level_values(levels),
        .result_valid(worker_done), .bottom_sum, .right_sum
    );

    av1_tile_coeff_queue #(.BLOCK_SLOTS(2)) queue (
        .clk, .reset(pipe_reset), .in_block_ready(queue_ready), .in_block_valid(dispatch),
        .in_block_x(block_x), .in_block_y(block_y), .in_row_valid(coeff_valid),
        .in_row_ready(coeff_ready), .in_row(levels), .commit(state == COMMIT),
        .out_block_valid(queued), .out_block_ready(syntax_ready),
        .out_block_x(syntax_x), .out_block_y(syntax_y),
        .out_row_valid(token_valid), .out_row_ready(token_ready), .out_row(syntax_row),
        .retire, .empty(queue_empty)
    );

    wire can_finish = !cache_busy && queue_empty && source_valid && !failed;
    av1_fixed_tile #(.TILE_WIDTH(WIDTH), .NO_FLUSH_FAST_PATH(1),
                     .RETIRE_NO_FLUSH_AT_COMMIT(1), .REUSE_BASE_SIGN_RECORD(1)) syntax (
        .coarse, .clk, .reset(pipe_reset), .start_valid(state == START_TILE), .keyframe(byte_key),
        .start_ready(tile_start_ready), .block_valid(queued), .block_ready(syntax_ready),
        .block_x(syntax_x), .block_y(syntax_y), .row_valid(token_valid),
        .row_ready(token_ready), .plane(), .row_levels(syntax_row), .block_done(retire),
        .finish(state == DRAIN && can_finish), .finish_ready(tile_finish_ready),
        .done(), .error(tile_error), .byte_valid(tile_valid), .byte_last(tile_last),
        .byte_data(tile_byte), .byte_ready(output_free && !failed)
    );

    // Keep a pending output beat stable even across a camera fault.
    // The last beat is only published after the camera verdict is known.
    always_ff @(posedge clk) begin
        if (clear) begin
            byte_valid <= 0;
            byte_last <= 0;
            byte_abort <= 0;
            discard <= 0;
            sent <= 0;
        end else begin
            if (failed) discard <= 1;
            if (output_free) begin
                byte_valid <= failed ? source_valid : tile_valid;
                byte_first <= !sent;
                byte_last <= failed || tile_last;
                byte_abort <= failed;
                byte_data <= failed ? 0 : tile_byte;
                if (tile_valid && !failed) sent <= 1;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (pipe_reset) begin
            state <= START_TILE;
            sb_x <= 0;
            sb_y <= 0;
            sub <= 0;
            plane <= 0;
        end else case (state)
            START_TILE: if (tile_start_ready) state <= SELECT_BLOCK;
            SELECT_BLOCK: if (dispatch && queue_ready) begin
                plane <= 0;
                state <= LOOKUP;
            end
            LOOKUP: state <= ADD_DC;
            ADD_DC: state <= ROUND_DC;
            ROUND_DC: state <= START_PLANE;
            START_PLANE: if (worker_ready) state <= TRANSFORM;
            TRANSFORM: if (worker_done) begin
                if (plane == 2) state <= COMMIT;
                else begin
                    plane <= plane + 1'b1;
                    state <= LOOKUP;
                end
            end
            COMMIT: begin
                sub <= sub + 1'b1;
                if (&sub) sb_x <= end_strip ? 0 : sb_x + 1'b1;
                if (end_strip) sb_y <= sb_y + 1'b1;
                state <= end_strip && sb_y == 5'(HEIGHT/64-1) ? DRAIN : SELECT_BLOCK;
            end
            DRAIN: if (can_finish && tile_finish_ready) state <= FINISH;
            FINISH: ; // final byte handshake clears the whole pipeline
            default: state <= START_TILE;
        endcase
    end
endmodule
