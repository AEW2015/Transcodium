`timescale 1ns/1ps
// AV2 v1.0.0, single tile, Q176 keys and inter pictures.
// Horizontal, vertical, horizontal, vertical splits produce 16x16 leaves
// in Morton order. BURST can replace sixteen zero inters by one 64x64 skip.
module av2_syntax #(parameter int WIDTH=320, HEIGHT=240, parameter bit AC=0, MOTION=0, BURST=0, ADAPTIVE=0) (
    input logic save_context, decay, input logic [7:0] decay_row,
    input logic mv_write,
    input logic [9:0] mv_addr,
    input logic [14:0] mv_data,
    input logic clk, reset, key, levels_valid,
    output logic levels_ready,
    input logic [32:0] levels,
    input logic [431:0] yac,
    input logic [111:0] uac,vac,
    output logic tile_valid, tile_last, tile_error,
    input logic tile_ready,
    output logic [7:0] tile_data,
    input logic merge_sb,
    output logic merged,
    output logic [18:0] frozen_length
);
    typedef enum logic [4:0] {
        WAIT_BLOCK, SPLIT, DIR, LEAF, MODE, IDX, UV_MODE, INTER, SKIP,
        MV, DRL, ZERO, EOB, TX, BASE, BR, SIGN, LITERAL, DRAIN, AC_RESIDUAL, UV_AC,
        GATHER, SHELL
    } phase_t;
    phase_t state, next_state;
    logic [4:0] sb_x, sb_y;
    logic [3:0] sub;
    logic [1:0] depth, plane;
    wire [6:0] x = {sb_x,sub[2],sub[0]};
    wire [6:0] y = {sb_y,sub[3],sub[1]};
    // Input map is raster ordered, bit 14 marks a constant 64x64 group.
    logic [14:0] field[0:1023];
    always_ff @(posedge clk) if(mv_write)field[mv_addr]<=mv_data;
    wire [9:0] location=10'(32'(y)*(WIDTH/16)+32'(x));
    wire [14:0] chosen=key ? 0 : field[location];
    logic new_motion,force_zero,near_new;
    logic signed [6:0] shift_x,shift_y;
    // Fixed single reference, no TMVP, bank or DRL reordering. Stack entry
    // zero is left-bottom if available, else top-right, else zero.
    logic [14:0] mv_north[0:127],mv_west[0:3];
    wire [3:0] shell_symbol;
    wire [4:0] shell_n;
    wire [14:0] shell_lo,shell_hi;
    wire shell_done,shell_literal;
    wire [1:0] edges = {y != 0,x != 0};
    // The upstream buffer classifies a complete superblock before offering
    // its first of 16 records. GATHER consumes the other fifteen without
    // emitting tokens. Reuse the normal single context write per cycle.
    wire gather = BURST && state == GATHER;
    wire combine = BURST && !key && merge_sb && chosen[14] && sub == 0;
    wire [14:0] left_top=x!=0 ? mv_west[y[1:0]] : 0;
    wire [14:0] left_bottom=x!=0 ? mv_west[combine?3:y[1:0]] : 0;
    wire [14:0] top_left=y!=0 ? mv_north[x] : 0;
    wire [14:0] top_right=y!=0 ? mv_north[combine ? x+7'd3 : x] : 0;
    wire [13:0] predictor=x!=0 ? left_bottom[13:0] : top_right[13:0];
    wire changed=predictor!=chosen[13:0];
    wire is_new=changed && |chosen[13:0];
    wire [14:0] store_mv={gather ? new_motion : is_new,chosen[13:0]};
    always_ff @(posedge clk)if(levels_valid && levels_ready)begin
       mv_west[y[1:0]]<=store_mv;
       mv_north[x]<=store_mv;
       if(!gather)begin
           new_motion<=is_new;
           force_zero<=changed && !(|chosen[13:0]);
           near_new<=left_bottom[14] || left_top[14] || top_left[14] || top_right[14];
           shift_x<=chosen[6:0]-predictor[6:0];
           shift_y<=chosen[13:7]-predictor[13:7];
       end
    end
    assign merged = combine && levels_valid && levels_ready;
    logic wide;
    wire end_sb = wide || &sub;
    wire end_picture = (sb_x == 5'(WIDTH/64-1) && sb_y == 5'((HEIGHT+63)/64-1) && end_sb);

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
    wire [4:0] current = {AC && |yac,(|levels[32:22] || |vac), (|levels[21:11] || |uac), levels[10], |levels[10:0]};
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

    logic [431:0] block_ac;
    logic ac_valid, ac_last, ac_literal;
    logic [3:0] ac_symbol;
    logic [4:0] ac_nsym;
    logic [14:0] ac_prev, ac_cur;
    wire [6:0] ac_context;
    // Only the coefficient CDFs depend on the frame quantizer. The mode,
    // partition, DRL and transform-type CDFs are shared by both profiles.
    wire q1 = 1'b1;
    wire [14:0] dc_sign = q1 ? (mixed ? 17575 : (a[1] || b[1]) ? 14224 : 19801) :
                               (mixed ? 15831 : (a[1] || b[1]) ? 13632 : 19041);
    wire [14:0] base0, base1, base2, base3;
    assign {base0,base1,base2,base3} = plane == 0 ?
        (q1 ? {15'd28567,15'd31870,15'd32438,15'd32629} : {15'd9881,15'd28329,15'd30354,15'd31217}) :
        (q1 ? {15'd30964,15'd32463,15'd32673,15'd32733} : {15'd28950,15'd31443,15'd32009,15'd32257});
    logic [111:0] saved_u,saved_v;
    wire [111:0] uv=plane==1 ? saved_u : saved_v;
    wire uv_ac=plane!=0 && |uv;
    wire all_zero = mag == 0 && !(plane == 0 && ctx[4]) && !uv_ac;
    wire uv_valid,uv_last,uv_literal;
    wire [7:0] uv_row;
    wire [3:0] uv_sym;
    wire [4:0] uv_n;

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
                symbol = new_motion ? 2 : force_zero ? 1 : 0;
                cur = adjacent == 0 ? 10043 : adjacent == 1 ? 21561 : 25411;
                next_state = force_zero ? ZERO : DRL;
                finish_block = force_zero && skip;
            end
            DRL: begin
                cur = adjacent == 0 ? 15721 : adjacent == 1 ? 21115 : 19567;
                finish_block = skip && !new_motion;
                next_state = new_motion ? SHELL : ZERO;
            end
            SHELL: begin
                nsym=shell_n;symbol=shell_symbol;prev=shell_lo;cur=shell_hi;
                finish_block=skip && shell_done;
                next_state=shell_done ? ZERO : SHELL;
            end
            ZERO: begin
                symbol = {3'b0,all_zero};
                case (plane)
                    0: cur = key ? 31298 : q1 ? 32727 : 31891;
                    1: cur = key ? (u_ctx == 0 ? 4777 : u_ctx == 1 ? 12522 : 20439)
                                 : q1 ? (u_ctx == 0 ? 1860 : u_ctx == 1 ? 9626 : 18115)
                                 : (u_ctx == 0 ? 5152 : u_ctx == 1 ? 15362 : 24814);
                    default: if (q1)
                        cur = ctx[2] ? (v_ctx == 0 ? 4536 : v_ctx == 1 ? 13035 : 21755)
                                     : (v_ctx == 0 ? 777 : v_ctx == 1 ? 6871 : 15620);
                    else
                        cur = ctx[2] ? (v_ctx == 0 ? 7648 : v_ctx == 1 ? 16148 : 24565)
                                     : (v_ctx == 0 ? 1439 : v_ctx == 1 ? 6191 : 14610);
                endcase
                prev = cur;
                finish_plane = all_zero;
                next_state = AC && plane == 0 ? AC_RESIDUAL : uv_ac ? UV_AC : EOB;
            end
            UV_AC: begin
                symbol=uv_sym;
                nsym=uv_n;
                finish_plane=uv_valid && uv_last && mag==0;
                if(uv_valid && uv_last && mag!=0) next_state=SIGN;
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
                cur = plane == 0 ? (key ? 1556 : q1 ? 3608 : 1954) : (q1 ? 14959 : 13125);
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
                    0: cur = q1 ? 13319 : 7943;
                    1: begin prev = q1 ? 13319 : 7943; cur = q1 ? 21082 : 14193; end
                    2: begin prev = q1 ? 21082 : 14193; cur = q1 ? 26725 : 20775; end
                    default: prev = q1 ? 26725 : 20775;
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
    logic [7:0] tok_row;
    wire tok_ready;
    wire advance = !tok_valid || tok_ready;
    av2_uv_symbols uv_writer(
        .clk,.reset,.start(advance && state==ZERO && uv_ac),
        .ready(advance && state==UV_AC),.v_plane(plane==2),.dc_mag(mag),
        .ac(uv),.valid(uv_valid),.last(uv_last),.literal(uv_literal),
        .symbol(uv_sym),.nsym(uv_n),.cdf_row(uv_row));
    mv_shell motion(.clk,.reset,.accept(advance && state==SHELL),.horiz(1'b1),
         .delta(shift_x),.secondary(shift_y),.sym(shell_symbol),.n(shell_n),.low(shell_lo),
         .high(shell_hi),.literal(shell_literal),.done(shell_done));
    if (AC) begin : residual
        av2_ac_symbols #(.N(55), .MOTION(MOTION)) writer (
            .clk, .reset, .key, .dc(block[10:0]), .ac(block_ac), .sign_cdf(dc_sign),
            .start(advance && state == ZERO && plane == 0 && !all_zero),
            .ready(advance && state == AC_RESIDUAL), .valid(ac_valid),
            .last(ac_last), .literal(ac_literal), .symbol(ac_symbol),
            .nsym(ac_nsym), .prev(ac_prev), .cur(ac_cur), .context_id(ac_context)
        );
    end else begin : dc_only
        assign ac_context = 0;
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
                             (state != AC_RESIDUAL || ac_valid) && (state!=UV_AC || uv_valid);
                tok_symbol <= symbol;
                tok_last <= finish_block && end_picture;
                tok_n <= nsym;
                tok_lo <= prev;
                tok_hi <= cur;
                tok_literal <= (state==SHELL && shell_literal) || (state==UV_AC && uv_literal) || (state == AC_RESIDUAL && ac_literal) || state == LITERAL || (state == SIGN && plane != 0);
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
                    block_ac <= yac; saved_u<=uac; saved_v<=vac;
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
                        sb_x <= sb_x == 5'(WIDTH/64-1) ? 0 : sb_x + 1'b1;
                        if (sb_x == 5'(WIDTH/64-1)) sb_y <= sb_y + 1'b1;
                    end
                end
            end
        end
    end

    wire code_valid, code_ready, code_last, code_literal, code_error;
    wire [3:0] code_symbol;
    wire [4:0] code_n;
    wire [14:0] code_lo, code_hi;
    if (ADAPTIVE) begin : adaptive
        // Row numbering follows av2_adaptive.initial_rows. Depth 3 drops
        // the left partition flag. Its split aliases depth 2, whereas
        // direction has an independent two-row table.
        wire [7:0] sign_row = mixed ? 8'd64 : a[1] || b[1] ? 8'd65 : 8'd66;
        wire [1:0] split_ctx = depth == 3 ? {partition_edges[1],1'b0} : partition_edges;
        wire [1:0] dir_ctx = depth == 3 ? {1'b0,partition_edges[1]} : partition_edges;
        always_ff @(posedge clk) if (advance) begin
            case (state)
                SPLIT: tok_row <= 8'd69 + {5'b0,depth[1],split_ctx};
                DIR: tok_row <= 8'd77 + {4'b0,depth,dir_ctx};
                LEAF: tok_row <= 93;
                MODE: tok_row <= 94;
                IDX: tok_row <= 95;
                UV_MODE: tok_row <= 96;
                INTER: tok_row <= 97;
                SKIP: tok_row <= 8'd98 + 8'(skip_ctx);
                SHELL: tok_row <= 8'd148;
                MV: tok_row <= near_new ? (adjacent==2 ? 8'd151 : 8'd149) : 8'd101 + 8'(adjacent);
                DRL: tok_row <= near_new ? (adjacent==2 ? 8'd152 : 8'd150) : 8'd104 + 8'(adjacent);
                ZERO: tok_row <= plane == 0 ? 8'd107 :
                                 plane == 1 ? 8'd108 + 8'(u_ctx) :
                                 (ctx[2] ? 8'd114 : 8'd111) + 8'(v_ctx);
                AC_RESIDUAL: tok_row <= ac_context == 64 ? sign_row : 8'(ac_context);
                UV_AC: tok_row <= uv_row;
                EOB: tok_row <= 117;
                BASE: tok_row <= 118;
                default: tok_row <= 0;
            endcase
        end
        wire [14:0] fixed_lo, fixed_hi;
        // Keep scanning coefficient tokens while the coder normalizes
        // intervals or propagates carries. Include the original CDF and
        // row index so the two costs consume precisely the same symbols.
        wire feed_valid, feed_ready, feed_last, feed_literal;
        wire [3:0] feed_symbol;
        wire [4:0] feed_n;
        wire [14:0] feed_lo, feed_hi;
        wire [7:0] feed_row;
    logic [7:0] resolved13;
    always_comb begin
       resolved13=tok_row;
       if(tok_row==148) case(tok_hi)
          15'd31579: resolved13=8'd156;
          15'd4324,15'd15300,15'd23690,15'd28697,15'd31282,15'd32359: resolved13=8'd157;
          15'd14587: resolved13=8'd158;
          15'd20966: resolved13=8'd159;
          15'd13189: resolved13=8'd160;
          15'd17943: resolved13=8'd161;
          15'd18934: resolved13=8'd162;
          15'd18928: resolved13=8'd163;
          15'd18696: resolved13=8'd164;
          15'd19044: resolved13=8'd165;
          15'd5663: resolved13=8'd166;
          15'd4856: resolved13=8'd167;
          15'd13445: resolved13=8'd168;
          15'd13541: resolved13=8'd169;
          15'd14045: resolved13=8'd170;
          15'd12888: resolved13=8'd171;
          default: resolved13=0;
       endcase
    end

        logic present13;
        logic [48:0] head13;
        assign tok_ready=!reset && (!present13 || feed_ready);
        always_ff @(posedge clk)begin
            if(reset)present13<=0;
            else if(tok_ready)begin
                present13<=tok_valid;
                head13<={tok_last,tok_literal,tok_symbol,tok_n,tok_lo,tok_hi,resolved13};
            end
        end
        assign feed_valid=present13;
        assign {feed_last,feed_literal,feed_symbol,feed_n,feed_lo,feed_hi,feed_row}=head13;
        av2_adaptive update (.save_context,.decay,.decay_row,
            .clk, .reset, .q1(!key), .in_valid(feed_valid), .in_ready(feed_ready),
            .in_last(feed_last), .in_literal(feed_literal), .in_symbol(feed_symbol),
            .in_nsyms(feed_n), .in_lo(feed_lo), .in_hi(feed_hi), .base_row(feed_row),
            .out_valid(code_valid), .out_ready(code_ready), .out_last(code_last),
            .out_literal(code_literal), .out_symbol(code_symbol), .out_nsyms(code_n),
            .out_lo(code_lo), .out_hi(code_hi), .frozen_lo(fixed_lo), .frozen_hi(fixed_hi)
        );
        assign tile_error=code_error;
        assign frozen_length=0;
    end else begin : frozen
        assign {code_valid,code_last,code_literal,code_symbol,code_n,code_lo,code_hi} =
               {tok_valid,tok_last,tok_literal,tok_symbol,tok_n,tok_lo,tok_hi};
        assign frozen_length = 0;
        assign tok_ready = code_ready;
        assign tile_error = code_error;
    end
    av2_range #(.FAST(AC)) coder (
        .clk, .rst(reset), .abort(1'b0), .in_valid(code_valid), .in_ready(code_ready),
        .in_last(code_last), .in_literal(code_literal), .in_symbol(code_symbol),
        .in_nsyms(code_n), .in_cdf_prev(code_lo), .in_cdf_cur(code_hi),
        .out_valid(tile_valid), .out_ready(tile_ready), .out_first(), .out_last(tile_last),
        .out_data(tile_data), .error(code_error), .length()
    );
endmodule
