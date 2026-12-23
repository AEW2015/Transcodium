`timescale 1ns/1ps
// Native-resolution key and chained LAST encoder. No image scaler.
module last_stream (
    output wire [3:0] rate_hint,
    input logic [3:0] aq_mode,
    input logic [3:0] selected,
    input logic key,
    input logic [4:0] sb_x_last, sb_y_last,
    input logic [15:0] step_q12,
    input logic [127:0] rd_data,
    input logic rd_valid, wr_ready,
    output logic rd_ready, wr_valid,
    output logic [127:0] wr_data,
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
    wire end_strip = sb_x == sb_x_last && &sub;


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

    // One previous and one replacement record. External RAM sends
    // exactly 17 beats per block in Morton order for inter pictures.
    // Output credit holds dispatch until the previous write has drained.
    logic [127:0] previous [0:15], replacement [0:15];
    logic [63:0] uv_in,uv_out;
    logic [31:0] uv_samples,uv_updated;
    logic [8:0] u0,u1,v0,v1;
    logic [9:0] us,vs;
    // The luma computation hides the three-stage mean predictor. Only
    // quantization uses this mean. Reconstruction uses all four samples.
    always_ff @(posedge clk) begin
        u0<=9'(uv_in[7:0])+9'(uv_in[23:16]);
        u1<=9'(uv_in[39:32])+9'(uv_in[55:48]);
        v0<=9'(uv_in[15:8])+9'(uv_in[31:24]);
        v1<=9'(uv_in[47:40])+9'(uv_in[63:56]);
        us<=10'(u0)+10'(u1)+10'd2;
        vs<=10'(v0)+10'(v1)+10'd2;
        for (int k=0;k<4;k++)
            uv_samples[8*k+:8]<=plane==1 ? uv_in[16*k+:8] : uv_in[16*k+8+:8];
    end
    logic [4:0] reads, writes;
    logic pending;
    wire [3:0] update_x;
    wire [127:0] updated;
    wire update_valid;
    assign rd_ready = !pipe_reset && !key && state == SELECT_BLOCK && reads < 17;
    assign wr_valid = pending && !pipe_reset;
    assign wr_data = writes == 16 ? {64'b0,uv_out} : replacement[writes[3:0]];
    assign byte_key = key;
    assign anchor_ready = !pending && (key || reads == 17);
    assign cache_busy = pending;
    wire [7:0] worker_dc = key ? dc_pixel : (plane == 1 ? us[9:2] : vs[9:2]);
    wire block_changed;
    always_ff @(posedge clk) begin
        if (pipe_reset) begin
            reads <= 0;
            writes <= 0;
            pending <= 0;
        end else begin
            if (rd_valid && rd_ready) begin
                if (reads == 16) uv_in <= rd_data[63:0];
                else previous[reads[3:0]] <= rd_data;
                reads <= reads + 1'b1;
            end
            if (update_valid) replacement[update_x] <= updated;
            if (state == TRANSFORM && worker_done && chroma) begin
                for(int k=0;k<4;k++) begin
                    if (plane==1) uv_out[16*k+:8]<=uv_updated[8*k+:8];
                    else uv_out[16*k+8+:8]<=uv_updated[8*k+:8];
                end
            end
            if (state == COMMIT) begin
                reads <= 0;
                writes <= 0;
                pending <= 1;
            end else if (wr_valid && wr_ready) begin
                if (writes == 16) pending <= 0;
                else writes <= writes + 1'b1;
            end
        end
    end

    // Causal byte feedback in 1/4096 byte units. The host supplies the
    // slope from the selected geometry and nominal frame duration.
    logic [15:0] actual;
    logic [27:0] target;
    logic signed [28:0] excess;
    logic [3:0] rate_diagonal;

    localparam logic [3:0] padding_policy = 4'd6;
    // 896x512 coded, 854x480 visible. The partial column starting at
    // x=848 remains visible. Keep the original 640 center blocks.
    wire aq_center = sb_x >= 2 && sb_x < 12 && sb_y >= 2 && sb_y < 6;
    wire aq_padding = (sb_x == 13 && sub[2]) || (sb_y == 7 && sub[3]);
    wire aq_native = aq_mode == 15 && step_q12 == 16'd7163 &&
                     sb_x_last == 13 && sb_y_last == 7;
    logic [15:0] aq_step;
    logic omit_padding;
    always_ff @(posedge clk) begin
        // Compute the next increment during block setup. The registered
        // suppression bit affects transform retention only. Keep the actual
        // rate pressure in the motion path and preserve every coded record.
        omit_padding <= 0;
        if (aq_mode[3] && step_q12 == 16'd7163)
            aq_step <= aq_center ? 16'd9216 : 16'd6023;
        else aq_step <= step_q12;
        if (aq_native) begin
            case (padding_policy)
                4'd6: begin
                    aq_step <= aq_padding ? 16'd1024 : aq_center ? 16'd12288 : 16'd4894;
                    omit_padding <= aq_padding;
                end
                default: ;
            endcase
        end
    end
    wire [3:0] retain_level = omit_padding ? 4'd15 : rate_diagonal;
    assign rate_hint = rate_diagonal;
    wire [3:0] pressure = excess[28] ? 0 :
        excess >= 29'sd917504 ? 4'd14 : excess[19:16];
    always_ff @(posedge clk) begin
        if (pipe_reset || state == START_TILE) begin
            actual <= 0;
            target <= 0;
            excess <= 0;
            rate_diagonal <= 0;
        end else begin
            if (tile_valid && output_free && !failed) actual <= actual + 1'b1;
            excess <= $signed({1'b0,actual,12'b0}) - $signed({1'b0,target});
            if (dispatch && queue_ready) begin
                target <= target + {12'd0,aq_step};
                rate_diagonal <= rate_force_minimal || {4'b0,actual} >= rate_tile_budget ?
                    4'd15 : pressure;
            end
        end
    end

    last_worker #(.QINDEX(120), .STREAM_ID(1)) worker (.aq_mode,.coarse,.f_request,.f_row,.i_request,.f_ready,.f_out,.i_ready,.i_out,.q_out,.f_data,.i_data,.f_result,.i_result,.q_level,.q_dequant,.q_cutoff,.q_dc,.active_event, .changed(block_changed),
        .clk, .reset(pipe_reset), .start_valid(start), .start_ready(worker_ready),
        .chroma, .uv_samples, .uv_updated, .dc_pixel(worker_dc), .inter(!byte_key), .rate_diagonal(retain_level),
        .previous, .update_valid, .update_x, .updated, .row_valid, .pixels, .level_valid(coeff_valid),
        .level_ready(coeff_ready), .level_values(levels),
        .result_valid(worker_done), .bottom_sum, .right_sum
    );

    wire syntax_skip;
    logic [3:0] mv_latch;
    wire [3:0] syntax_mv;
    always_ff @(posedge clk) if (rd_valid && rd_ready) mv_latch<=selected;
    av1_tile_coeff_queue #(.BLOCK_SLOTS(2)) queue (
        .clk, .reset(pipe_reset), .in_block_ready(queue_ready), .in_block_valid(dispatch),
        .in_block_x(block_x), .in_block_y(block_y), .in_row_valid(coeff_valid),
        .in_row_ready(coeff_ready), .in_row(levels), .commit(state == COMMIT),
        .mv_in(byte_key ? 4'd0 : mv_latch), .mv_out(syntax_mv),
        .allow_skip(!byte_key), .out_block_skip(syntax_skip),
        .out_block_valid(queued), .out_block_ready(syntax_ready),
        .out_block_x(syntax_x), .out_block_y(syntax_y),
        .out_row_valid(token_valid), .out_row_ready(token_ready), .out_row(syntax_row),
        .retire, .empty(queue_empty)
    );

    wire can_finish = !cache_busy && queue_empty && source_valid && !failed;
    av1_fixed_tile #(.TILE_WIDTH(1920), .NO_FLUSH_FAST_PATH(1),
                     .RETIRE_NO_FLUSH_AT_COMMIT(1), .REUSE_BASE_SIGN_RECORD(1)) syntax (
        .coarse, .clk, .reset(pipe_reset), .start_valid(state == START_TILE), .keyframe(byte_key),
        .start_ready(tile_start_ready), .block_valid(queued), .block_ready(syntax_ready),
        .mv_in(syntax_mv),.cols({sb_x_last[3:0],2'b0}+6'd4),
        .block_skip(syntax_skip), .block_x(syntax_x), .block_y(syntax_y), .row_valid(token_valid),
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
                state <= end_strip && sb_y == sb_y_last ? DRAIN : SELECT_BLOCK;
            end
            DRAIN: if (can_finish && tile_finish_ready) state <= FINISH;
            FINISH: ; // final byte handshake clears the whole pipeline
            default: state <= START_TILE;
        endcase
    end
endmodule
