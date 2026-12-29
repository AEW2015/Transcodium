`timescale 1ns/1ps
// Iteration 10 staggered scorer with a longer reach and an eight-bank ring.
// PROFILE 0 tests the complete even lattice then 3x3 windows. PROFILE 1
// thins the vertical grid except near zero, then uses 5x5 windows. PROFILE 2
// uses the same thinned grid everywhere. Each cell accepts 16 current words,
// then 80 reference lines of 5 words at row start or 1 east word otherwise.
// dx,dy hold 5 signed 7-bit half-luma vectors in TL,TR,BL,BR,whole order.
module reach13 #(
    parameter integer PROFILE=1,
    parameter integer FEED=0
)(
    input wire clk,reset,in_valid,row_start,
    input wire [127:0] in_data,
    output wire in_ready,out_valid,
    input wire out_ready,
    output wire [34:0] dx,dy,
    output wire [109:0] metric,
    output logic [9:0] probes,
    output wire [127:0] prior_east
);
    localparam integer LANES=8;
    localparam [2:0] R=PROFILE==0?1:2;
    localparam [2:0] SRC=0,LOAD=1,SCAN=2,DRAIN=3,FREEZE=4,SEED=5,HOLD=6;
    logic [2:0] state;
    logic [3:0] line_idx;
    logic [6:0] line_no,top,left;
    logic [2:0] bank,origin;
    logic full,fine,unique_seed;
    logic [4:0] wait_count;
    logic [2:0] seed,fine_row;
    logic [26:0] best[0:4];
    logic [6:0] bx[0:4],by[0:4],cx[0:4],cy[0:4];
    logic [31:0] cur[0:15];
    function automatic [6:0] mag(input [6:0] v);
        mag=v>=32?v-32:32-v;
    endfunction
    assign in_ready=state==SRC || state==LOAD;
    assign out_valid=state==HOLD;
    for(genvar q=0;q<5;q++)begin: outputs
        assign dx[7*q+:7]=(bx[q]-7'd32)<<1;
        assign dy[7*q+:7]=(by[q]-7'd32)<<1;
        assign metric[22*q+:22]=best[q][26:5];
    end
    // On line 2*r+(c%2), samples occupy columns 4*j+2*(c%2)+(r%2).
    wire [1:0] xoff={line_idx[0],line_idx[1]};
    wire [31:0] source_samples;
    for(genvar i=0;i<4;i++)
        assign source_samples[8*i+:8]=in_data[32*i+8*xoff+:8];

    // Six physical slots hold five live words per line. The spare slot
    // makes the row cyclic at 96 bytes, exactly three sets of eight 4-byte
    // banks. One 32-bit read per bank yields a rotated, contiguous 32-byte
    // stripe. At most 27 bytes plus a 0..3 byte alignment offset are used.
    wire [7:0] position={1'b0,origin,4'd0}+{1'b0,left}+{6'd0,xoff};
    wire [6:0] rr=top+{3'b0,line_idx};
    // Optional shared transfer to a radius-16 integer search. On a
    // horizontal shift the previous east slot is immediately west of the
    // slot being written. Its selected half is never written that cycle.
    wire [2:0] previous=bank==0?5:bank-1'b1;
    wire export_word=FEED!=0 && state==LOAD && !full && in_valid &&
                     line_no>=16 && line_no<64;
    wire [255:0] raw;
    logic old_half;
    always_ff @(posedge clk)old_half<=previous[0];
    assign prior_east=FEED==0?128'b0:(old_half?raw[255:128]:raw[127:0]);
    for(genvar b=0;b<8;b++)begin: strip
        wire [2:0] section=position[7:5]+3'(position[4:2]>b);
        wire [1:0] page=section>=3 ? 2'(section-3) : section[1:0];
        wire [8:0] read_address=export_word?{previous[2:1],line_no}:{page,rr};
        wire [8:0] write_address={bank[2:1],line_no};
`ifdef REACH_DISTRIBUTED
        (* ram_style="distributed" *)
`else
        (* syn_ramstyle="block_ram", ram_style="block" *)
`endif
        logic [31:0] mem[0:335];
        logic [31:0] rd;
        always_ff @(posedge clk)begin
            if(state==LOAD && in_valid && bank[0]==(b>=4))
                mem[write_address]<=in_data[32*(b%4)+:32];
            if(state==SCAN||export_word)rd<=mem[read_address];
        end
        assign raw[32*b+:32]=rd;
    end
    logic [4:0] offset;
    logic [1:0] residual;
    logic [255:0] region;
    logic [215:0] stripe;
    logic [31:0] s0,s1,s2;
    wire [511:0] base_shift={raw,raw}>>{offset[4:2],5'b0};
    wire [255:0] fine_shift=region>>{residual,3'b0};

    // The compact profile retains even dx on every fourth row. Odd
    // multiples of two inside the central radius-10 diamond are optional.
    wire doubled=!fine;
    wire core=PROFILE==1 && top>=20 && top<44;
    // Also visit dy = +/-30. Without those two probes, a compact
    // lattice plus radius-2 refinement cannot reach +/-31 vertically.
    wire edge_row=top==2 || top==60;
    wire [6:0] next_top=top+((PROFILE==0 || core || edge_row)?7'd2:7'd4);
    wire [6:0] next_left=left+7'd16;
    wire [6:0] first_next=((PROFILE==1&&next_top[1]&&next_top!=62)?7'd22:7'd2)+mag(next_top);
    wire [6:0] last_col=((PROFILE==1&&top[1]&&top!=2&&top!=62)?7'd42:7'd62)-mag(top);
    logic [6:0] xp[0:6],yp[0:6];
    logic [3:0] lp[0:6];
    logic [6:0] vp,dp;
    logic [LANES-1:0] lane_ok[0:6];
    wire [LANES-1:0] ok;
    for(genvar l=0;l<LANES;l++)begin: mask
        wire [6:0] pos=left+(doubled?7'(2*l):7'(l));
        assign ok[l]=fine ? (unique_seed && l<=2*R && (l!=R||fine_row!=R) &&
                               mag(pos)+mag(top)<=31) : pos<=last_col;
    end
    always_ff @(posedge clk)begin
        offset<=position[4:0];
        s0<=cur[line_idx];
        s1<=s0;s2<=s1;
        region<=base_shift[255:0];residual<=offset[1:0];stripe<=fine_shift[215:0];
        vp<=reset?0:{vp[5:0],state==SCAN};
        dp<={dp[5:0],doubled};
        xp[0]<=left;yp[0]<=top;lp[0]<=line_idx;lane_ok[0]<=ok;
        for(integer i=1;i<=6;i++)begin
            xp[i]<=xp[i-1];yp[i]<=yp[i-1];lp[i]<=lp[i-1];lane_ok[i]<=lane_ok[i-1];
        end
    end

    // One row of four staggered samples per lane per tick. Alternate columns
    // in the same 8x8 quadrant sum into the same signed accumulator.
    wire signed [12:0] final_sum[0:2*LANES-1];
    wire [19:0] final_sse[0:2*LANES-1];
    for(genvar l=0;l<LANES;l++)begin: lanes
        logic signed [8:0] diff[0:3],delayed[0:3];
        logic [15:0] square[0:3];
        for(genvar p=0;p<4;p++)begin: pixels
            wire [7:0] pix=dp[2]?stripe[32*p+16*l+:8]:stripe[32*p+8*l+:8];
            wire signed [17:0] product=diff[p]*diff[p];
            always_ff @(posedge clk)begin
                diff[p]<=$signed({1'b0,s2[8*p+:8]})-$signed({1'b0,pix});
                square[p]<=product[15:0];delayed[p]<=diff[p];
            end
        end
        for(genvar p=0;p<2;p++)begin: pair
            localparam integer N=2*l+p;
            logic signed [9:0] sum2;
            logic [16:0] sse2;
            logic signed [12:0] sum;
            logic [19:0] sse;
            always_ff @(posedge clk)begin
                sum2<=delayed[2*p]+delayed[2*p+1];
                sse2<={1'b0,square[2*p]}+{1'b0,square[2*p+1]};
                sum<=($signed({{3{sum2[9]}},sum2})+(lp[5][2:0]==0?13'sd0:sum));
                sse<={3'd0,sse2}+(lp[5][2:0]==0?20'd0:sse);
            end
            assign final_sum[N]=sum;
            assign final_sse[N]=sse;
        end
    end
    // Every 8 rows produce up to 8 pairs of sums. Serialize in ascending x.
    // Reuse two 13-bit squarers for all lanes, preserving strict tie order.
    logic [32:0] pending[0:2*LANES-1];
    logic [LANES-1:0] valids;
    logic low_half;
    logic [6:0] sx,sy;
    logic stride2;
    logic [2:0] index;
    wire [2:0] sel=index & 3'(LANES-1);
    always_ff @(posedge clk)begin
        if(reset)valids<=0;
        else if(vp[6] && lp[6][2:0]==7)begin
            for(integer i=0;i<2*LANES;i++) pending[i]<={final_sum[i],final_sse[i]};
            valids<=lane_ok[6];sx<=xp[6];sy<=yp[6];stride2<=dp[6];
            low_half<=lp[6][3];index<=0;
        end else begin
            index<=index+1'b1;sx<=sx+(stride2?2:1);valids<=valids>>1;
        end
    end
    logic [2:0] idx_a,idx_b,idx_c;
    logic [6:0] ax,ay,tx,ty,ux,uy;
    logic [4:0] dist_c;
    logic [2:0] half_pipe,valid_pipe;
    wire [6:0] distance=mag(tx)+mag(ty);
    always_ff @(posedge clk)begin
        valid_pipe<=reset?0:{valid_pipe[1:0],valids[0]};
        half_pipe<={half_pipe[1:0],low_half};
        idx_a<=sel;idx_b<=idx_a;idx_c<=idx_b;
        ax<=sx;ay<=sy;tx<=ax;ty<=ay;ux<=tx;uy<=ty;dist_c<=distance[4:0];
    end
    wire [19:0] scores[0:3];
    for(genvar p=0;p<2;p++)begin: corr
        wire [32:0] pair=pending[2*sel+p];
        logic signed [12:0] sum;
        logic [19:0] a,b,corrected;
        logic [19:0] top_score[0:7];
        logic [25:0] sum_sq;
        always_ff @(posedge clk)begin
            sum<=pair[32:20];a<=pair[19:0];
            sum_sq<=sum*sum;b<=a;
            corrected<=b-sum_sq[24:5];
            if(valid_pipe[2]&&!half_pipe[2])top_score[idx_c]<=corrected;
        end
        assign scores[p+2]=corrected;
        assign scores[p]=top_score[idx_c];
    end
    logic [21:0] candidate[0:4];
    logic [6:0] px,py;
    logic [4:0] tie_cost;
    logic retire;
    always_ff @(posedge clk)begin
        retire<=!reset && valid_pipe[2] && half_pipe[2];
        px<=ux;py<=uy;tie_cost<=dist_c;
        for(integer i=0;i<4;i++)candidate[i]<={2'd0,scores[i]};
        candidate[4]<={2'd0,scores[0]}+{2'd0,scores[1]}+{2'd0,scores[2]}+{2'd0,scores[3]};
        if(state==SRC && in_valid && line_idx==0)begin
            probes<=0;
            for(integer i=0;i<5;i++)best[i]<='1;
        end else if(retire)begin
            probes<=probes+1'b1;
            for(integer i=0;i<5;i++)if({candidate[i],tie_cost}<best[i])begin
                best[i]<={candidate[i],tie_cost};bx[i]<=px;by[i]<=py;
            end
        end
    end

    logic duplicate;
    always_comb begin
        duplicate=0;
        for(integer i=0;i<4;i++)if(i<seed && cx[i]==cx[seed] && cy[i]==cy[seed])duplicate=1;
    end
    always_ff @(posedge clk)begin
        if(reset)begin
            state<=SRC;origin<=0;line_idx<=0;seed<=0;fine<=0;
        end else case(state)
            SRC: if(in_valid)begin
                cur[line_idx]<=source_samples;
                if(line_idx==0)begin
                    full<=row_start;
                    bank<=row_start?0:(origin==0?5:origin-1'b1);
                    origin<=row_start?0:(origin==5?0:origin+1'b1);
                end
                if(line_idx==15)begin state<=LOAD;line_no<=0;end
                line_idx<=line_idx+1'b1;
            end
            LOAD: if(in_valid)begin
                if(full)bank<=bank==4?0:bank+1'b1;
                if(!full || bank==4)begin
                    if(line_no==79)begin
                        state<=SCAN;fine<=0;top<=2;left<=32;
                    end else line_no<=line_no+1'b1;
                end
            end
            SCAN: begin
                line_idx<=line_idx+1'b1;
                if(line_idx==15)begin
                    if(fine)begin
                        if(fine_row<2*R)begin top<=top+1'b1;fine_row<=fine_row+1'b1;end
                        else if(seed<4)begin state<=SEED;seed<=seed+1'b1;end
                        else begin state<=DRAIN;wait_count<=20;end
                    end else if(next_left<=last_col)left<=next_left;
                    else if(next_top<64)begin top<=next_top;left<=first_next;end
                    else begin state<=DRAIN;wait_count<=20;end
                end
            end
            DRAIN: if(wait_count!=0)wait_count<=wait_count-1'b1;
                   else state<=!fine?FREEZE:HOLD;
            FREEZE: begin
                for(integer i=0;i<5;i++)begin cx[i]<=bx[i];cy[i]<=by[i];end
                fine<=1;seed<=0;state<=SEED;
            end
            SEED: begin
                unique_seed<=!duplicate;
                left<=cx[seed]-{4'd0,R};top<=cy[seed]-{4'd0,R};fine_row<=0;
                state<=SCAN;
            end
            HOLD: if(out_ready)state<=SRC;
            default: state<=SRC;
        endcase
    end
`ifndef SYNTHESIS
    initial assert(PROFILE>=0 && PROFILE<=2);
    always_ff @(posedge clk)if(!reset)begin
        if(state==LOAD)assert(line_no<80 && bank<6);
        if(export_word)assert(previous[0]!=bank[0]);
        if(state==SCAN)assert(rr<80 && origin<6 && left<64);
        if(retire)assert(mag(px)+mag(py)<=31);
    end
`endif
endmodule
