`timescale 1ns/1ps
// Raster input contract matches local_search. Load 16 current rows, then
// 48 reference rows of three 16-byte words at row_start, one east word
// otherwise. Pixel 0 is bits 7:0. Result i occupies bits 6*i +: 6,
// signed half-pixels. Order TL, TR, BL, BR, whole. metric omits the tie rank.
module qscan13 #(
    parameter integer LANES=7
)(
    input wire clk,reset,in_valid,row_start,
    output wire [5:0] qx,qy,
    output wire qread,
    input wire [159:0] stripe,
    input wire [127:0] in_data,
    output wire in_ready,out_valid,
    input wire out_ready,
    output wire [29:0] dx,dy,
    output wire [109:0] metric,
    output logic [9:0] probes
);
    localparam [2:0] SRC=0,LOAD=1,SCAN=2,DRAIN=3,HOLD=4;
    logic [2:0] state;
    logic [3:0] line_idx;
    logic [5:0] line_no,top,left;
    logic [1:0] bank,origin;
    logic full;
    logic [4:0] wait_count;
    logic [25:0] best[0:4];
    logic [5:0] bx[0:4],by[0:4];
    logic [31:0] cur[0:15];
    function automatic [1:0] step(input [1:0] v);
        step=v==2?0:v+1'b1;
    endfunction
    function automatic [5:0] mag(input [5:0] v);
        mag=v>=16?v-16:16-v;
    endfunction
    assign in_ready=state==SRC || state==LOAD;
    assign out_valid=state==HOLD;
    for(genvar q=0;q<5;q++)begin: outputs
        assign dx[6*q+:6]=(bx[q]-6'd16)<<1;
        assign dy[6*q+:6]=(by[q]-6'd16)<<1;
        assign metric[22*q+:22]=best[q][25:4];
    end
    // On line 2*r+(c%2), samples occupy columns 4*j+2*(c%2)+(r%2).
    wire [1:0] xoff={line_idx[0],line_idx[1]};
    wire [31:0] source_samples;
    for(genvar i=0;i<4;i++)
        assign source_samples[8*i+:8]=in_data[32*i+8*xoff+:8];

    wire [5:0] rr=top+{2'b0,line_idx};
    assign qx=left+{4'b0,xoff};
    assign qy=rr;
    assign qread=state==SCAN;
    logic [31:0] s0,s1,s2;
    wire [5:0] inc=1;
    wire [5:0] next_top=top+inc;
    wire [5:0] next_left=left+6'(LANES);
    wire [5:0] last_col=6'd32-inc-mag(top);
    logic [5:0] xp[0:6],yp[0:6];
    logic [3:0] lp[0:6];
    logic [6:0] vp;
    logic [LANES-1:0] lane_ok[0:6];
    wire [LANES-1:0] ok;
    for(genvar l=0;l<LANES;l++)begin: mask
        wire [5:0] pos=left+6'(l);
        assign ok[l]=pos<=last_col;
    end
    always_ff @(posedge clk)begin
        s0<=cur[line_idx];s1<=s0;s2<=s1;
        vp<=reset?0:{vp[5:0],state==SCAN};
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
            wire [7:0] pix=stripe[32*p+8*l+:8];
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
    logic [5:0] sx,sy;
    logic [2:0] index;
    wire [2:0] sel=index;
    always_ff @(posedge clk)begin
        if(reset)valids<=0;
        else if(vp[6] && lp[6][2:0]==7)begin
            for(integer i=0;i<2*LANES;i++) pending[i]<={final_sum[i],final_sse[i]};
            valids<=lane_ok[6];sx<=xp[6];sy<=yp[6];
            low_half<=lp[6][3];index<=0;
        end else begin
            index<=index+1'b1;sx<=sx+1'b1;valids<=valids>>1;
        end
    end
    logic [2:0] idx_a,idx_b,idx_c;
    logic [5:0] ax,ay,tx,ty,ux,uy;
    logic [3:0] dist_c;
    logic [2:0] half_pipe,valid_pipe;
    wire [5:0] distance=mag(tx)+mag(ty);
    always_ff @(posedge clk)begin
        valid_pipe<=reset?0:{valid_pipe[1:0],valids[0]};
        half_pipe<={half_pipe[1:0],low_half};
        idx_a<=sel;idx_b<=idx_a;idx_c<=idx_b;
        ax<=sx;ay<=sy;tx<=ax;ty<=ay;ux<=tx;uy<=ty;dist_c<=distance[3:0];
    end
    wire [19:0] scores[0:3];
    for(genvar p=0;p<2;p++)begin: corr
        wire [32:0] pair=pending[2*(sel==7?0:sel)+p];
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
    logic [5:0] px,py;
    logic [3:0] tie_cost;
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

    always_ff @(posedge clk)begin
        if(reset)begin
            state<=SRC;origin<=0;line_idx<=0;
        end else case(state)
            SRC: if(in_valid)begin
                cur[line_idx]<=source_samples;
                if(line_idx==0)begin
                    full<=row_start;
                    bank<=row_start?0:origin;
                    origin<=row_start?0:step(origin);
                end
                if(line_idx==15)begin state<=LOAD;line_no<=0;end
                line_idx<=line_idx+1'b1;
            end
            LOAD: if(in_valid)begin
                if(full)bank<=step(bank);
                if(!full || bank==2)begin
                    if(line_no==47)begin
                        state<=SCAN;top<=1;left<=16;
                    end else line_no<=line_no+1'b1;
                end
            end
            SCAN: begin
                line_idx<=line_idx+1'b1;
                if(line_idx==15)begin
                    if(next_left<=last_col)left<=next_left;
                    else if(next_top<32)begin top<=next_top;left<=inc+mag(next_top);end
                    else begin state<=DRAIN;wait_count<=20;end
                end
            end
            DRAIN: if(wait_count!=0)wait_count<=wait_count-1'b1;
                   else state<=HOLD;
            HOLD: if(out_ready)state<=SRC;
            default: state<=SRC;
        endcase
    end
endmodule
