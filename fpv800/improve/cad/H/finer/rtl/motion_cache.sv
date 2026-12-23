`timescale 1ns/1ps
// Six rows of 16x16 blocks, with one row of old neighbours on each side
// of the current 64-line stripe. Request pairs of adjacent Morton blocks
// in *row* order. A request always returns 34 consecutive 128-bit beats.
// No refill may evict rows needed by a pending search or chosen replay.
module motion_cache (
    input logic clk, frame_reset, key, small_frame, motion_enable,
    input logic [3:0] cost_code, rate_hint,
    input logic [7:0] min_gain_per_sample,
    input logic src_valid,
    output logic src_ready,
    input logic [127:0] src_row,
    input logic rd_ready,
    output logic [127:0] rd_data,
    output logic rd_valid,
    output logic [3:0] selected,
    output logic [15:0] baseline_sad, best_sad, selected_sad,
    output logic req_valid,
    input logic req_ready,
    output logic [9:0] req_pair,
    input logic ref_valid,
    output logic ref_ready,
    input logic [127:0] ref_data,
    output logic [14:0] released,
    output logic done
);
    typedef enum logic [2:0] {BOOT, REQUEST, FILL, START, SEARCH, REPLAY, FINISHED} state_t;
    state_t state;
    // Sizes include the complete 64-pixel coded border.
    wire [3:0] last_sb = small_frame ? 4'd9 : 4'd13;
    wire [2:0] last_stripe = small_frame ? 3'd5 : 3'd7;
    logic [2:0] stripe, base_slot;
    logic [3:0] sb_x, sub;
    wire [5:0] x = {sb_x, sub[2], sub[0]};
    wire [4:0] y = {stripe, sub[3], sub[1]};
    // Refill y increases monotonically. Retain rows (4*n-1, 4*n) across
    // a stripe advance. Only the first and last stripes have five valid rows.
    logic [4:0] fill_y;
    logic [2:0] fill_slot;
    logic [4:0] fill_pair;
    logic fill_odd;
    logic [4:0] fill_beat;
    wire [6:0] sb_row_start = small_frame ? 7'(fill_y[4:2])*7'd10 : 7'(fill_y[4:2])*7'd14;
    wire [6:0] fill_sb = sb_row_start + 7'(fill_pair[4:1]);
    assign req_pair = {fill_sb, fill_y[1], fill_pair[0], fill_y[0]};
    assign req_valid = !frame_reset && state == REQUEST;
    assign ref_ready = !frame_reset && state == FILL;
    assign done = !frame_reset && state == FINISHED;
    wire store = ref_valid && ref_ready;
    wire fill_row_end = fill_pair == {last_sb,1'b1};
    wire fill_end = fill_y == {last_stripe,2'b11} || fill_y == {stripe,2'b00}+5'd4;
    wire [3:0] store_bank = {fill_slot, fill_odd};
    function automatic [8:0] word_addr(input logic [4:0] pair_x, beat);
        word_addr = {pair_x,4'b0} + 9'(pair_x) + 9'(beat);
    endfunction
    wire [8:0] store_addr = word_addr(fill_pair,fill_beat);

    // A nonzero offset must keep every visible source sample inside the
    // visible reference. Padding-only blocks use the co-located prediction.
    wire visible = small_frame ? y <= 22 : (x <= 53 && y <= 29);
    wire [4:0] cols = (!small_frame && x == 53) ? 5'd6 : 5'd16;
    wire [4:0] rows = (small_frame && y == 22) ? 5'd8 : 5'd16;
    wire left_ok = visible && x != 0;
    wire right_ok = visible && (small_frame ? x < 39 : x < 52);
    wire up_ok = visible && y != 0;
    wire down_ok = visible && (small_frame ? y < 21 : y < 29);
    // IDs 9,10 read the same stripe and require two full neighbours.
    // The terminal partial source column at x=53 may still choose left.
    wire ll_ok = visible && x >= 2;
    wire rr_ok = visible && (small_frame ? x < 38 : x < 51);
    // Four interleaved U,V pairs per block. Each is a 2x8 strip.
    wire [3:0] mid = 4'(base_slot) + 4'({sub[3],sub[1]});
    wire [2:0] center_slot = mid >= 6 ? 3'(mid-6) : 3'(mid);
    logic [2:0] lookup;
    logic [63:0] uv_pre, uv_left, uv_mid, uv_right, merged_uv;
    wire [5:0] look_x=lookup==0 && x!=0 ? x-6'd1 :
                      lookup==2 && x<(small_frame ? 39:55) ? x+6'd1 : x;
    always_ff @(posedge clk) begin
        if (frame_reset) lookup<=7;
        else if (state==START && start_ready && motion_enable) lookup<=0;
        else if (lookup<4) lookup<=lookup+1'b1;
    end
    for (genvar k=0;k<2;k++) begin : uv_slices
        (* ram_style="block", syn_ramstyle="block_ram" *) logic [31:0] uv_table[0:511];
        always_ff @(posedge clk) begin
            if (store && fill_beat==16)
                uv_table[{fill_slot,fill_pair,fill_odd}]<=ref_data[k*32+:32];
            if (lookup<3)
                uv_pre[k*32+:32]<=uv_table[{center_slot,look_x}];
        end
    end
    always_ff @(posedge clk) begin
        if (lookup==1) uv_left<=uv_pre;
        if (lookup==2) uv_mid<=uv_pre;
        if (lookup==3) uv_right<=uv_pre;
        case (selected)
            11: merged_uv<={uv_mid[47:0],uv_left[63:48]};
            12: merged_uv<={uv_right[15:0],uv_mid[63:16]};
            13: merged_uv<={uv_mid[31:0],uv_left[63:32]};
            14: merged_uv<={uv_right[31:0],uv_mid[63:32]};
            default: merged_uv<=uv_mid;
        endcase
    end
    wire right4_ok = right_ok || (!small_frame && visible && x==52);
    wire [14:0] legal = {right_ok, left_ok, right4_ok, left_ok,
                         rr_ok, ll_ok, down_ok && right_ok, down_ok && left_ok, up_ok && right_ok,
                        up_ok && left_ok, down_ok, up_ok, right_ok, left_ok, 1'b1};
    wire start_ready, scan_ready, result_valid;
    wire [3:0] winner, sad_candidate, sad_column;
    wire [15:0] base_cost, best_cost, chosen_cost;
    wire start_valid = state == START && motion_enable;
    logic response_valid;
    wire response_ready = (state == SEARCH && scan_ready) || (state == REPLAY && rd_ready);
    wire advance = !response_valid || response_ready;
    wire search_valid = response_valid && state == SEARCH;
    assign rd_valid = !frame_reset && response_valid && state == REPLAY;
    aligned_sad sad (
        .clk, .reset(frame_reset), .start_valid, .start_ready, .legal,
        .cost_code, .rate_hint, .x, .y({1'b0,y}), .cols(small_frame ? 6'd40 : 6'd56),
        .visible_cols(cols), .visible_rows(rows), .min_gain_per_sample,
        .src_valid, .src_ready, .src_row, .ref_valid(search_valid), .ref_ready(scan_ready),
        .ref_column(rd_data), .candidate(sad_candidate), .column(sad_column),
        .result_valid, .result_ready(state == SEARCH),
        .baseline_sad(base_cost), .best_sad(best_cost), .selected_sad(chosen_cost), .selected(winner));

    // Issue synchronously at one column per clock. The tag used for issuing
    // runs ahead of the selector's input by the read pipeline depth.
    logic [3:0] candidate;
    logic [4:0] beat, accepted;
    wire scan = state == SEARCH && scan_ready && candidate < 15;
    wire replay = state == REPLAY && beat < 17;
    wire issue = scan || replay;
    // Resolve legality before issuing the first read of each vector.
    // The command may stall while the earlier in-flight response is held.
    logic [13:0] following;
    logic [3:0] choice;
    wire left = choice == 1 || choice == 5 || choice == 7;
    wire right = choice == 2 || choice == 6 || choice == 8;
    wire up = choice == 3 || choice == 5 || choice == 6;
    wire down = choice == 4 || choice == 7 || choice == 8;
    // Four-pixel segments. Carry or borrow selects the adjacent block.
    logic signed [3:0] offset4;
    always_comb case(choice)
        11: offset4=-4'sd1;
        12: offset4= 4'sd1;
        13: offset4=-4'sd2;
        14: offset4= 4'sd2;
        default: offset4=0;
    endcase
    wire [3:0] segment={2'b0,beat[3:2]}+(beat[4] ? 4'b0 : offset4);
    wire [4:0] read_beat={beat[4],segment[1:0],beat[1:0]};
    wire [5:0] read_x = choice == 9 ? x-6'd2 : choice == 10 ? x+6'd2 :
                        (left || segment[3]) ? x-1'b1 : (right || segment[3:2]==1) ? x+1'b1 : x;
    wire [3:0] sy = 4'(base_slot) + 4'({sub[3], sub[1]}) + (up ? 4'd15 : down ? 4'd1 : 4'd0);
    wire [2:0] read_slot = sy == 15 ? 3'd5 : sy >= 6 ? 3'(sy-6) : 3'(sy);
    wire [3:0] bank = {read_slot,read_x[0]};
    wire [8:0] addr = word_addr(read_x[5:1],read_beat);
    logic [3:0] cmd_bank, bank_q;
    logic [2:0] row_q;
    logic [8:0] cmd_addr;
    logic cmd_valid, mem_valid, parity_valid;
    logic cmd_uv,mem_uv,parity_uv;
    logic [127:0] ram_q [0:11], parity_q [0:5];

    // Two x-parities per row. Each bank has 28 complete records at 480p
    // (476 of 512 words). No record is split at a RAM depth boundary.
    for (genvar k=0; k<12; k++) begin : row_banks
        for (genvar lane=0; lane<4; lane++) begin : slices
            (* ram_style="block", syn_ramstyle="block_ram" *) logic [31:0] ram [0:511];
            always_ff @(posedge clk) begin
                if (store && store_bank==k) ram[store_addr] <= ref_data[32*lane+:32];
                if (advance && cmd_valid && cmd_bank==k) ram_q[k][32*lane+:32] <= ram[cmd_addr];
            end
        end
    end
    always_ff @(posedge clk) begin
        if (frame_reset) begin
            cmd_valid <= 0; mem_valid <= 0; parity_valid <= 0; response_valid <= 0;
        end else if (advance) begin
            cmd_uv<=replay && beat==16 && selected>=11;
            mem_uv<=cmd_uv; parity_uv<=mem_uv;
            cmd_valid <= issue; cmd_bank <= bank; cmd_addr <= addr;
            mem_valid <= cmd_valid; bank_q <= cmd_bank;
            parity_valid <= mem_valid; row_q <= bank_q[3:1];
            for (int k=0; k<6; k++) parity_q[k] <= bank_q[0] ? ram_q[2*k+1] : ram_q[2*k];
            response_valid <= parity_valid;
            if (parity_valid) rd_data <= parity_uv ? {64'd0,merged_uv} : parity_q[row_q];
        end
    end

    always_ff @(posedge clk) begin
        if (frame_reset) begin
            state <= BOOT; stripe <= 0; base_slot <= 0; sb_x <= 0; sub <= 0;
            fill_y <= 0; fill_slot <= 0; fill_pair <= 0; fill_beat <= 0; fill_odd <= 0;
            released <= 0; candidate <= 0; beat <= 0; accepted <= 0;
            following <= 0; choice <= 0;
            selected <= 0; baseline_sad <= 0; best_sad <= 0; selected_sad <= 0;
        end else begin
            case (state)
                BOOT: state <= key ? FINISHED : REQUEST;
                REQUEST: if (req_ready) state <= FILL;
                FILL: if (store) begin
                    if (fill_beat != 16) fill_beat <= fill_beat+1'b1;
                    else begin
                        fill_beat <= 0; fill_odd <= !fill_odd;
                        if (fill_odd) begin
                            state <= REQUEST;
                            if (fill_row_end) begin
                                fill_pair <= 0;
                                fill_slot <= fill_slot == 5 ? 0 : fill_slot+1'b1;
                                fill_y <= fill_y+1'b1;
                                if (fill_end) state <= START;
                            end else fill_pair <= fill_pair+1'b1;
                        end
                    end
                end
                START: begin
                    following <= legal[14:1]; choice <= 0;
                    candidate <= 0; beat <= 0; accepted <= 0;
                    if (!motion_enable) begin selected <= 0; state <= REPLAY; end
                    else if (start_ready) state <= SEARCH;
                end
                SEARCH: begin
                    if (advance && scan) begin
                        if (beat == 15) begin
                            following <= {1'b0,following[13:1]};
                            choice <= following[0] ? candidate+4'd1 : 4'd0;
                            beat <= 0; candidate <= candidate+1'b1;
                        end else beat <= beat+1'b1;
                    end
                    if (result_valid) begin
                        choice <= winner;
                        selected <= winner; baseline_sad <= base_cost;
                        best_sad <= best_cost; selected_sad <= chosen_cost;
                        state <= REPLAY;
                    end
                end
                REPLAY: begin
                    if (advance && replay) beat <= beat+1'b1;
                    if (rd_valid && rd_ready) begin
                        if (accepted != 16) accepted <= accepted+1'b1;
                        else begin
                            // The backing store cannot accept a replacement
                            // until this complete prediction reached the lane.
                            released <= released+15'd17;
                            state <= START;
                            sub <= sub+1'b1;
                            if (&sub) begin
                                if (sb_x != last_sb) sb_x <= sb_x+1'b1;
                                else begin
                                    sb_x <= 0;
                                    if (stripe == last_stripe) state <= FINISHED;
                                    else begin
                                        stripe <= stripe+1'b1;
                                        base_slot <= base_slot == 0 ? 4 : base_slot-3'd2;
                                        state <= REQUEST;
                                    end
                                end
                            end
                        end
                    end
                end
                default: ;
            endcase
`ifdef VERILATOR
            if (issue && choice !== (replay ? selected : (scan && legal[candidate] ? candidate : 4'd0)))
                $fatal(1,"invalid registered vector selection");
            if (issue && (read_x > (small_frame ? 39 : 55)))
                $fatal(1,"horizontal read outside active stripe");
            if (replay && selected>=11 && lookup<4) $fatal(1,"chroma lookup unfinished");
            if (store && (store_addr >= 476 || store_bank >= 12)) $fatal(1,"invalid stripe write");
            if (issue && (addr >= 476 || bank >= 12)) $fatal(1,"invalid stripe read");
            if (store && (cmd_valid || mem_valid || parity_valid || response_valid))
                $fatal(1,"refill overlaps pending read");
            if (state == REPLAY && !legal[selected]) $fatal(1,"invalid vector selected");
`endif
        end
    end
endmodule
