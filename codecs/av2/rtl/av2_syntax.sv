`timescale 1ns/1ps
// AV2 v1.0.0, single tile, Q80 keys and optional Q128 inter pictures.
// Horizontal, vertical, horizontal, vertical splits produce 16x16 leaves
// in Morton order. BURST can replace sixteen zero inters by one 64x64 skip.
module av2_syntax #(parameter bit AC=0, parameter bit MOTION=0, parameter bit BURST=0) (
    input logic clk, reset, key, levels_valid,
    output logic levels_ready,
    input logic [32:0] levels,
    input logic [279:0] yac,
    output logic tile_valid, tile_last, tile_error,
    input logic tile_ready,
    output logic [7:0] tile_data,
    input logic merge_sb,
    output logic merged
);
    typedef enum logic [4:0] {
        WAIT_BLOCK, SPLIT, DIR, LEAF, MODE, IDX, UV_MODE, INTER, SKIP,
        MV, DRL, ZERO, EOB, TX, BASE, BR, SIGN, LITERAL, DRAIN, AC_RESIDUAL,
        GATHER
    } phase_t;
    phase_t state, next_state;
    logic [4:0] sb_x, sb_y;
    logic [3:0] sub;
    logic [1:0] depth, plane;
    wire [6:0] x = {sb_x,sub[2],sub[0]};
    wire [6:0] y = {sb_y,sub[3],sub[1]};
    wire [1:0] edges = {y != 0,x != 0};
    // The upstream buffer classifies a complete superblock before offering
    // its first of 16 records. GATHER consumes the other fifteen without
    // emitting tokens. Reuse the normal single context write per cycle.
    wire gather = BURST && state == GATHER;
    wire combine = BURST && !key && merge_sb && sub == 0;
    assign merged = combine && levels_valid && levels_ready;
    logic wide;
    wire end_sb = wide || &sub;
    wire end_picture = (sb_x == 29 && sb_y == 16 && end_sb);

    // §8.3.2. Only smaller adjacent leaves contribute to the partition
    // context. At a 64x64 boundary an unsplit neighbor never contributes.
    // Mode and DRL contexts still use spatial availability (edges).
    (* ram_style="distributed" *) logic wide_north [0:31];
    logic wide_west;
    logic [1:0] partition_edges;

    // Context is {AC present, V nonzero, U nonzero, Y sign, Y nonzero}.
    (* ram_style="distributed" *) logic [4:0] north [0:127];
    logic [4:0] west [0:3];
    logic [4:0] a,b,ctx;
    wire [4:0] current = {AC && |yac,|levels[32:22], |levels[21:11], levels[10], |levels[10:0]};
    logic [32:0] block;
    wire [10:0] value = plane == 0 ? block[10:0] :
                        plane == 1 ? block[21:11] : block[32:22];
    wire [9:0] mag = value[10] ? -value[9:0] : value[9:0];
    wire skip = ctx == 0;
    wire [1:0] adjacent = {1'b0,edges[0]} + {1'b0,edges[1]};
    // §5.20.5. A large skip probes above-right and left-bottom first.
    // At frame edges, fall back to the near end of the available side.
    logic far_a, far_b;
    wire [1:0] wide_ctx = {1'b0,edges[1] ? far_a : b == 0} +
                          {1'b0,edges[0] ? far_b : a == 0};
    wire [1:0] skip_ctx = edges == 0 ? 0 : wide ? wide_ctx :
        edges == 1 ? {b == 0,1'b0} : edges == 2 ? {a == 0,1'b0} :
        {1'b0,a == 0} + {1'b0,b == 0};
    wire [1:0] u_ctx = {1'b0,a[2]} + {1'b0,b[2]};
    wire [1:0] v_ctx = {1'b0,a[3]} + {1'b0,b[3]};
    wire mixed = (a[1:0] == 0 && b[1:0] == 0) ||
                 (a[0] && b[0] && a[1] != b[1]);

    logic [279:0] block_ac;
    logic ac_valid, ac_last, ac_literal;
    logic [3:0] ac_symbol;
    logic [4:0] ac_nsym;
    logic [14:0] ac_prev, ac_cur;
    // Only the coefficient CDFs depend on the frame quantizer. The mode,
    // partition, DRL and transform-type CDFs are shared by both profiles.
    wire q1 = MOTION && !key;
    wire [14:0] dc_sign = q1 ? (mixed ? 16540 : (a[1] || b[1]) ? 14804 : 18312) :
                               (mixed ? 15831 : (a[1] || b[1]) ? 13632 : 19041);
    wire [14:0] base0, base1, base2, base3;
    assign {base0,base1,base2,base3} = plane == 0 ?
        (q1 ? {15'd27239,15'd31085,15'd31883,15'd32247} : {15'd9881,15'd28329,15'd30354,15'd31217}) :
        (q1 ? {15'd29843,15'd32183,15'd32562,15'd32675} : {15'd28950,15'd31443,15'd32009,15'd32257});
    wire all_zero = mag == 0 && !(plane == 0 && ctx[4]);

    // §9, a split flag and direction per internal node. AV2 square splits
    // are unavailable at these sizes. Order the case by depth and top/left.
    logic [14:0] split_cdf, dir_cdf;
    always_comb begin
        case ({depth,partition_edges})
            0:  {split_cdf,dir_cdf} = {15'd20492,15'd19330};
            1:  {split_cdf,dir_cdf} = {15'd8099,15'd26218};
            2:  {split_cdf,dir_cdf} = {15'd6963,15'd15921};
            3:  {split_cdf,dir_cdf} = {15'd1529,15'd24318};
            4:  {split_cdf,dir_cdf} = {15'd20492,15'd15278};
            5:  {split_cdf,dir_cdf} = {15'd8099,15'd21921};
            6:  {split_cdf,dir_cdf} = {15'd6963,15'd10137};
            7:  {split_cdf,dir_cdf} = {15'd1529,15'd14621};
            8:  {split_cdf,dir_cdf} = {15'd21934,15'd13854};
            9:  {split_cdf,dir_cdf} = {15'd11984,15'd18380};
            10: {split_cdf,dir_cdf} = {15'd10440,15'd10750};
            11: {split_cdf,dir_cdf} = {15'd3474,15'd17505};
            12,13: {split_cdf,dir_cdf} = {15'd21934,15'd10594};
            default: {split_cdf,dir_cdf} = {15'd10440,15'd7000};
        endcase
    end

    // Rice parameter 1. The 5-zero escape is followed by order-2 Exp-Golomb.
    // Right-aligned 0..22 bit code. Prepare it while coding the sign.
    wire [9:0] excess = mag - (plane == 0 ? 10'd8 : 10'd5);
    wire [9:0] escaped = excess - 10'd6;
    logic [3:0] msb;
    always_comb begin
        msb = 0;
        for (int i=0; i<10; i++) if (escaped[i]) msb = 4'(i);
    end
    logic [21:0] bits;
    logic [4:0] remaining;
    wire high_range = mag >= (plane == 0 ? 10'd8 : 10'd5);

    logic [3:0] symbol;
    logic [4:0] nsym;
    logic [14:0] prev, cur;
    logic finish_plane, finish_block;
    always_comb begin
        symbol = 0;
        nsym = 2;
        prev = 0;
        cur = 0;
        next_state = state;
        finish_plane = 0;
        finish_block = 0;
        case (state)
            SPLIT: begin
                symbol = {3'b0,!wide};
                prev = split_cdf;
                cur = split_cdf;
                next_state = wide ? INTER : DIR;
            end
            DIR: begin
                symbol = {3'b0,depth[0]};
                prev = dir_cdf;
                cur = dir_cdf;
                next_state = depth == 3 ? LEAF : SPLIT;
            end
            LEAF: begin cur = 24961; next_state = key ? MODE : INTER; end
            MODE: begin nsym = 4; cur = 28863; next_state = IDX; end
            IDX: begin nsym = 8; cur = 15175; next_state = UV_MODE; end
            UV_MODE: begin nsym = 8; cur = 9363; next_state = ZERO; end
            INTER: begin symbol = 1; prev = 1522; next_state = SKIP; end
            SKIP: begin
                symbol = {3'b0,skip};
                cur = skip_ctx == 0 ? 25865 : skip_ctx == 1 ? 14316 : 4598;
                prev = cur;
                next_state = MV;
            end
            MV: begin
                nsym = 3;
                cur = adjacent == 0 ? 10043 : adjacent == 1 ? 21561 : 25411;
                next_state = DRL;
            end
            DRL: begin
                cur = adjacent == 0 ? 15721 : adjacent == 1 ? 21115 : 19567;
                finish_block = skip;
                next_state = ZERO;
            end
            ZERO: begin
                symbol = {3'b0,all_zero};
                case (plane)
                    0: cur = key ? 18946 : q1 ? 32415 : 31891;
                    1: cur = key ? (u_ctx == 0 ? 5170 : u_ctx == 1 ? 12844 : 22336)
                                 : q1 ? (u_ctx == 0 ? 2774 : u_ctx == 1 ? 14855 : 24976)
                                 : (u_ctx == 0 ? 5152 : u_ctx == 1 ? 15362 : 24814);
                    default: if (q1)
                        cur = ctx[2] ? (v_ctx == 0 ? 8426 : v_ctx == 1 ? 16919 : 25248)
                                     : (v_ctx == 0 ? 1341 : v_ctx == 1 ? 7768 : 16044);
                    else
                        cur = ctx[2] ? (v_ctx == 0 ? 7648 : v_ctx == 1 ? 16148 : 24565)
                                     : (v_ctx == 0 ? 1439 : v_ctx == 1 ? 6191 : 14610);
                endcase
                prev = cur;
                finish_plane = all_zero;
                next_state = AC && plane == 0 ? AC_RESIDUAL : EOB;
            end
            AC_RESIDUAL: begin
                symbol = ac_symbol;
                nsym = ac_nsym;
                prev = ac_prev;
                cur = ac_cur;
                finish_plane = ac_valid && ac_last;
            end
            EOB: begin
                nsym = plane == 0 ? 8 : 7;
                cur = plane == 0 ? (key ? 321 : q1 ? 2998 : 1954) : (q1 ? 9398 : 13125);
                next_state = !key && plane == 0 ? TX : BASE;
            end
            TX: begin // In the reduced two-element inter set, index 1 is DCT_DCT.
                symbol = 1; prev = 16384; next_state = BASE;
            end
            BASE: begin
                nsym = 5;
                symbol = mag > 4 ? 4'd4 : mag[3:0] - 1'b1;
                case (symbol)
                    0: cur = base0;
                    1: begin prev = base0; cur = base1; end
                    2: begin prev = base1; cur = base2; end
                    3: begin prev = base2; cur = base3; end
                    default: prev = base3;
                endcase
                next_state = plane == 0 && mag >= 5 ? BR : SIGN;
            end
            BR: begin
                nsym = 4;
                symbol = mag >= 8 ? 4'd3 : mag[3:0] - 4'd5;
                case (symbol)
                    0: cur = q1 ? 11992 : 7943;
                    1: begin prev = q1 ? 11992 : 7943; cur = q1 ? 17977 : 14193; end
                    2: begin prev = q1 ? 17977 : 14193; cur = q1 ? 23847 : 20775; end
                    default: prev = q1 ? 23847 : 20775;
                endcase
                next_state = SIGN;
            end
            SIGN: begin
                symbol = {3'b0,value[10]};
                cur = dc_sign;
                prev = cur;
                finish_plane = !high_range;
                next_state = LITERAL;
            end
            LITERAL: begin
                symbol = {3'b0,bits[remaining-1'b1]};
                finish_plane = remaining == 1;
            end
            default: next_state = state;
        endcase
        if (finish_plane) begin
            finish_block = plane == 2;
            next_state = ZERO;
        end
        if (finish_block) next_state = end_picture ? DRAIN : WAIT_BLOCK;
    end

    logic tok_valid, tok_last, tok_literal;
    logic [3:0] tok_symbol;
    logic [4:0] tok_n;
    logic [14:0] tok_lo, tok_hi;
    wire tok_ready;
    wire advance = !tok_valid || tok_ready;
    if (AC) begin : residual
        av2_ac_symbols #(.N(36), .MOTION(MOTION)) writer (
            .clk, .reset, .key, .dc(block[10:0]), .ac(block_ac), .sign_cdf(dc_sign),
            .start(advance && state == ZERO && plane == 0 && !all_zero),
            .ready(advance && state == AC_RESIDUAL), .valid(ac_valid),
            .last(ac_last), .literal(ac_literal), .symbol(ac_symbol),
            .nsym(ac_nsym), .prev(ac_prev), .cur(ac_cur)
        );
    end else begin : dc_only
        assign {ac_valid,ac_last,ac_literal,ac_symbol,ac_nsym,ac_prev,ac_cur} = '0;
    end
    assign levels_ready = (state == WAIT_BLOCK || gather) && !reset;
    always_ff @(posedge clk) begin
        if (reset) begin
            sb_x <= 0;
            sb_y <= 0;
            sub <= 0;
            wide <= 0;
            state <= WAIT_BLOCK;
            tok_valid <= 0;
        end else begin
            if (advance) begin
                tok_valid <= state != WAIT_BLOCK && state != DRAIN && !gather &&
                             (state != AC_RESIDUAL || ac_valid);
                tok_symbol <= symbol;
                tok_last <= finish_block && end_picture;
                tok_n <= nsym;
                tok_lo <= prev;
                tok_hi <= cur;
                tok_literal <= (state == AC_RESIDUAL && ac_literal) || state == LITERAL || (state == SIGN && plane != 0);
            end
            if (levels_valid && levels_ready) begin
                north[x] <= current;
                west[y[1:0]] <= current;
                if (gather) begin
                    // First visit to column 3 and row 3 in Morton order,
                    // before their previous contexts have been overwritten.
                    if (sub == 5) far_a <= north[x] == 0;
                    if (sub == 10) far_b <= west[y[1:0]] == 0;
                    sub <= sub + 1'b1;
                    if (&sub) state <= SPLIT;
                end else begin
                    block <= levels;
                    block_ac <= yac;
                    a <= y == 0 ? 0 : north[x];
                    b <= x == 0 ? 0 : west[y[1:0]];
                    ctx <= current;
                    plane <= 0;
                    depth <= sub[1] ? 3 : sub[2] ? 2 : sub[3] ? 1 : 0;
                    partition_edges <= edges & {!(BURST && y[1:0] == 0 && wide_north[sb_x]),
                                                 !(BURST && x[1:0] == 0 && wide_west)};
                    wide <= combine;
                    if (combine) begin
                        state <= GATHER;
                        sub <= 1;
                    end else state <= sub[0] ? LEAF : SPLIT;
                end
            end else if (advance) begin
                state <= next_state;
                if (state == DIR) depth <= depth + 1'b1;
                if (state == SIGN) begin
                    if (excess < 10) begin
                        bits <= {20'b0,1'b1,excess[0]};
                        remaining <= 5'd2 + {2'b0,excess[3:1]};
                    end else begin
                        bits <= {12'b0,escaped};
                        remaining <= {msb,1'b0} + 5'd4;
                    end
                end else if (state == LITERAL) remaining <= remaining - 1'b1;
                if (finish_plane) plane <= plane + 1'b1;
                if (finish_block) begin
                    sub <= wide ? 0 : sub + 1'b1;
                    if (end_sb) begin
                        wide_north[sb_x] <= wide;
                        wide_west <= wide;
                        sb_x <= sb_x == 29 ? 0 : sb_x + 1'b1;
                        if (sb_x == 29) sb_y <= sb_y + 1'b1;
                    end
                end
            end
        end
    end

    av2_range #(.FAST(AC)) coder (
        .clk, .rst(reset), .abort(1'b0), .in_valid(tok_valid), .in_ready(tok_ready),
        .in_last(tok_last), .in_literal(tok_literal), .in_symbol(tok_symbol),
        .in_nsyms(tok_n), .in_cdf_prev(tok_lo), .in_cdf_cur(tok_hi),
        .out_valid(tile_valid), .out_ready(tile_ready), .out_first(), .out_last(tile_last),
        .out_data(tile_data), .error(tile_error)
    );
endmodule
