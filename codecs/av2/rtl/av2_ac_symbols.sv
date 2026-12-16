`timescale 1ns/1ps
// AV2 v1.0.0 nonzero luma 16x16 DCT_DCT, frozen coefficient CDFs.
// Pulse start after txb_skip=0. Keep key, dc, ac and sign_cdf stable until
// last && valid && ready. N includes DC, 2..64. Scan position 1 is ac[7:0].
// The caller owns all plane flags and maintains DC sign / skip contexts.
module av2_ac_symbols #(
    parameter integer N = 36,
    parameter bit MOTION = 0
) (
    input logic clk, reset, start, key,
    input logic [10:0] dc,
    input logic [(N-1)*8-1:0] ac,
    input logic [14:0] sign_cdf,
    output logic valid, last, literal,
    input logic ready,
    output logic [3:0] symbol,
    output logic [4:0] nsym,
    output logic [14:0] prev, cur,
    output logic [6:0] context_id
);
    typedef enum logic [3:0] {
        IDLE, BOUNDS, EOB, OFFSET, TX, FETCH, SUM, BASE, BR,
        SIGN_READ, SIGN, RICE, LENGTH, BITS
    } state_t;
    state_t state;
    wire push = !valid || ready;
    logic [5:0] cdf_row;
    logic [14:0] single;
    wire q1 = MOTION && !key;
    av2_ac_tables tables (
        .row({q1,cdf_row}), .binary_cdf(single), .idx(symbol[2:0]), .prev, .cur
    );

    // Two-level priority trees for the first/last nonzero. Knowing both
    // positions avoids scanning the zero tail at the end of the sign pass.
    function automatic [2:0] high8(input logic [7:0] mask);
        begin
            high8 = 0;
            for (int j=0; j<8; j++) if (mask[j]) high8 = 3'(j);
        end
    endfunction
    function automatic [2:0] low8(input logic [7:0] mask);
        begin
            low8 = 0;
            for (int j=7; j>=0; j--) if (mask[j]) low8 = 3'(j);
        end
    endfunction
    wire [63:0] nz;
    wire [7:0] word [0:63];
    assign word[0] = dc[7:0];
    assign nz[0] = |dc;
    for (genvar j=1; j<64; j++) begin : g_levels
        if (j < N) assign word[j] = ac[(j-1)*8 +: 8];
        else assign word[j] = 0;
        assign nz[j] = |word[j];
    end
    logic [7:0] groups;
    logic [2:0] lo [0:7], hi [0:7];
    wire [2:0] h = high8(groups);
    wire [2:0] l = low8(groups);
    wire [5:0] top = {h,hi[h]};
    logic [5:0] first, tail, pos;
    logic [2:0] offset_bit;
    wire [2:0] eob_group = high8({1'b0,tail,1'b1});
    wire [7:0] selected = word[pos];
    wire [10:0] current = pos == 0 ? dc : {{3{selected[7]}},selected};
    logic [10:0] signed_level;
    wire [10:0] abs_level = signed_level[10] ? -signed_level : signed_level;
    wire lf = pos < 10;

    // Reverse diagonal scan. For i=d*(d+1)/2+x the next vertical and
    // horizontal coefficients are i+d+1 and i+d+2. Two steps give offsets
    // 2*d+3..2*d+5. A short sliding history replaces five random reads.
    function automatic [3:0] diagonal(input logic [5:0] idx);
        diagonal = idx < 1 ? 0 : idx < 3 ? 1 : idx < 6 ? 2 :
                   idx < 10 ? 3 : idx < 15 ? 4 : idx < 21 ? 5 :
                   idx < 28 ? 6 : idx < 36 ? 7 : idx < 45 ? 8 :
                   idx < 55 ? 9 : 10;
    endfunction
    logic [3:0] diag;
    logic [2:0] history [1:25];
    wire [14:0] window [0:10];
    // The two reduced transform-type contexts share a starting CDF.
    // Keep them distinct when adapting. Row 64 is resolved by the
    // caller using the spatial sign vote. Bypass tokens ignore the ID.
    assign context_id = cdf_row != 63 ? {1'b0,cdf_row} :
        single == 16384 ? ((tail == 0 || tail == 1 || tail == 16) ? 7'd68 : 7'd67) :
        single == (q1 ? 18326 : 16391) ? 7'd63 : 7'd64;
    for (genvar d=0; d<=10; d++) begin : g_window
        assign window[d] = {history[d+1],history[d+2],history[2*d+4],
                            history[2*d+3],history[2*d+5]};
    end
    logic [2:0] va, vb, vc, vd, ve;
    function automatic [4:0] clipped(input logic [2:0] val, input logic low_freq);
        clipped = !low_freq && val > 3 ? 5'd3 : {2'b0,val};
    endfunction
    wire [4:0] sum_base = clipped(va,lf) + clipped(vb,lf) + clipped(vc,lf)
                        + clipped(vd,lf) + clipped(ve,lf) + 5'd1;
    wire [4:0] sum_br = {2'b0,va} + {2'b0,vb} + {2'b0,vc} + 5'd1;
    logic [3:0] ctx_base;
    logic [2:0] ctx_br, base_sym, br_sym;
    logic add_br;
    wire [5:0] ctx4 = ctx_base > 4 ? 6'd4 : {2'b0,ctx_base};
    wire [5:0] base_row =
        pos == tail ? (pos == 0 ? 6'd36 : lf ? 6'd37 : pos <= 32 ? 6'd38 : 6'd39) :
        pos == 0 ? (ctx_base > 8 ? 6'd8 : {2'b0,ctx_base}) :
        pos < 3 ? (ctx_base > 6 ? 6'd15 : 6'd9 + {2'b0,ctx_base}) :
        (lf ? 6'd16 : pos < 21 ? 6'd21 : pos < 36 ? 6'd26 : 6'd31) + ctx4;
    wire [5:0] br_row = (pos == 0 ? 6'd40 : lf ? 6'd47 : 6'd54) + {3'b0,ctx_br};
    wire [2:0] limit = lf ? 3'd5 : 3'd3;
    wire [3:0] threshold = lf ? 4'd8 : 4'd6;
    wire extended = abs_level >= {7'b0,threshold};
    wire [9:0] excess = abs_level[9:0] - {6'b0,threshold};

    // Sign and high range pass. Only escaped levels update the running
    // average. All AC levels are <=128, DC is visited last, so seven bits
    // suffice for the average when selecting the next Rice order.
    logic [6:0] average;
    logic [9:0] hr, code;
    logic [2:0] order;
    logic [4:0] remaining;
    logic [2:0] extension;
    logic escape;
    wire [10:0] next_sum = {4'b0,average} + {1'b0,excess};
    wire [2:0] rice_m = average[6] ? 6 : average[5] ? 5 : average[4] ? 4 :
                        average[3] ? 3 : average[2] ? 2 : 1;
    logic [9:0] cutoff, escaped, regular;
    always_comb begin
        case (order)
            1: begin cutoff = 10;  escaped = hr - 10'd6;   regular = {8'b0,1'b1,hr[0]}; end
            2: begin cutoff = 24;  escaped = hr - 10'd16;  regular = {7'b0,1'b1,hr[1:0]}; end
            3: begin cutoff = 48;  escaped = hr - 10'd32;  regular = {6'b0,1'b1,hr[2:0]}; end
            4: begin cutoff = 96;  escaped = hr - 10'd64;  regular = {5'b0,1'b1,hr[3:0]}; end
            5: begin cutoff = 192; escaped = hr - 10'd128; regular = {4'b0,1'b1,hr[4:0]}; end
            default: begin cutoff = 384; escaped = hr - 10'd256; regular = {3'b0,1'b1,hr[5:0]}; end
        endcase
    end
    logic [3:0] msb;
    always_comb begin
        msb = 0;
        for (int k=0; k<10; k++) if (code[k]) msb = 4'(k);
    end
    wire [21:0] padded_code = {12'b0,code};

    // A one-token holding register lets the next magnitude fetch and
    // context calculation overlap a stalled output. An unstalled base
    // token takes three clocks. Its optional BR token takes one more.
    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            valid <= 0;
            last <= 0;
        end else begin
            if (push) begin
                valid <= 0;
                last <= 0;
                literal <= 0;
                nsym <= 2;
                symbol <= 0;
                cdf_row <= 63;
                single <= 0;
            end
            case (state)
                IDLE: if (start) begin
                    for (int j=0; j<8; j++) begin
                        groups[j] <= |nz[8*j +: 8];
                        hi[j] <= high8(nz[8*j +: 8]);
                        lo[j] <= low8(nz[8*j +: 8]);
                    end
                    for (int j=1; j<=25; j++) history[j] <= 0;
                    average <= 0;
                    state <= BOUNDS;
                end
                BOUNDS: begin
                    tail <= top;
                    pos <= top;
                    first <= {l,lo[l]};
                    diag <= diagonal(top);
                    state <= EOB;
                end
                EOB: if (push) begin
                    valid <= 1;
                    symbol <= {1'b0,eob_group};
                    nsym <= 8;
                    cdf_row <= key ? 61 : 62;
                    offset_bit <= eob_group - 3'd2;
                    state <= eob_group > 1 ? OFFSET : key ? FETCH : TX;
                end
                OFFSET: if (push) begin
                    valid <= 1;
                    symbol <= {3'b0,tail[offset_bit]};
                    single <= q1 ? 18326 : 16391;
                    literal <= offset_bit != eob_group - 3'd2;
                    offset_bit <= offset_bit - 1'b1;
                    if (offset_bit == 0) state <= key ? FETCH : TX;
                end
                TX: if (push) begin
                    valid <= 1;
                    symbol <= 1;
                    single <= 16384;
                    state <= FETCH;
                end
                FETCH: begin
                    signed_level <= current;
                    {va,vb,vc,vd,ve} <= window[diag];
                    state <= SUM;
                end
                SUM: begin
                    for (int j=2; j<=25; j++) history[j] <= history[j-1];
                    history[1] <= abs_level > 5 ? 3'd5 : abs_level[2:0];
                    ctx_base <= sum_base[4:1];
                    ctx_br <= sum_br > 13 ? 3'd6 : sum_br[3:1];
                    add_br <= abs_level >= {8'b0,limit};
                    base_sym <= abs_level >= {8'b0,limit} ? limit : abs_level[2:0];
                    br_sym <= extended ? 3'd3 : abs_level[2:0] - limit;
                    state <= BASE;
                end
                BASE: if (push) begin
                    valid <= 1;
                    cdf_row <= base_row;
                    symbol <= {1'b0,base_sym} - {3'b0,pos == tail};
                    nsym <= (lf ? 5'd6 : 5'd4) - {4'b0,pos == tail};
                    if (add_br) state <= BR;
                end
                BR: if (push) begin
                    valid <= 1;
                    cdf_row <= br_row;
                    symbol <= {1'b0,br_sym};
                    nsym <= 4;
                end
                SIGN_READ: begin
                    signed_level <= current;
                    if (nz[pos]) state <= SIGN;
                    else pos <= pos - 1'b1;
                end
                SIGN: if (push) begin
                    valid <= 1;
                    symbol <= {3'b0,signed_level[10]};
                    literal <= pos != 0;
                    single <= sign_cdf;
                    last <= pos == first && !extended;
                    if (extended) begin
                        hr <= excess;
                        order <= rice_m;
                        average <= next_sum[7:1];
                        state <= RICE;
                    end else begin
                        state <= pos == first ? IDLE : SIGN_READ;
                        pos <= pos - 1'b1;
                    end
                end
                RICE: begin
                    escape <= hr >= cutoff;
                    code <= hr >= cutoff ? escaped : regular;
                    extension <= order == 1 ? 3'd4 : 3'd6 - order;
                    remaining <= 5'(hr >> order) + {2'b0,order} + 5'd1;
                    state <= LENGTH;
                end
                LENGTH: begin
                    if (escape) remaining <= {msb,1'b0} + {2'b0,extension};
                    state <= BITS;
                end
                BITS: if (push) begin
                    valid <= 1;
                    literal <= 1;
                    symbol <= {3'b0,padded_code[remaining-1'b1]};
                    remaining <= remaining - 1'b1;
                    if (remaining == 1) begin
                        last <= pos == first;
                        state <= pos == first ? IDLE : SIGN_READ;
                        pos <= pos - 1'b1;
                    end
                end
                default: state <= IDLE;
            endcase
            if (push && (state == BR || (state == BASE && !add_br))) begin
                pos <= pos == 0 ? tail : pos - 1'b1;
                diag <= diagonal(pos - 1'b1);
                state <= pos == 0 ? SIGN_READ : FETCH;
            end
        end
    end
endmodule
