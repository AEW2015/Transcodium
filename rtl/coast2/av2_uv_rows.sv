`timescale 1ns/1ps
// Scan 1 vertical, scan 2 horizontal. Cache both projections of the
// reconstructed, clipped reference. Trial passes read those projections
// only. Final passes reconstruct one full row per cycle alongside luma.
module av2_uv_rows #(parameter int BLOCKS=320,AW=$clog2(BLOCKS), MIN_LEVEL=2,
        parameter int LIMIT=5, PRICE_SHIFT=10, KEY_MIN=1)(
    input wire rd39,wr39,plane39,
    input wire [11:0] addr39,
    input wire [63:0] wd39,
    input wire dump, output wire [127:0] dump_uv,
    input wire ref_load,
    input wire [AW+2:0] ref_addr,
    input wire [127:0] ref_color,
    output wire [15:0] loaded_mean,
    input wire [3:0] keep,
    output wire [47:0] projections,
    output wire [31:0] candidates,
    input wire clk,reset,visit,difference,scale,quant,inverse,commit,key,omit,
    input wire [AW-1:0] ordinal,
    input wire [79:0] moment,
    input wire [11:0] step,
    input wire [17:0] reciprocal,
    input wire [7:0] price,
    input wire [15:0] predictor,
    input wire [21:0] dc,
    output wire [31:0] ac,
    output wire [15:0] avg,
    output wire [1023:0] result,
    output wire [25:0] gain
);
    function automatic logic signed [7:0] tap(input logic [2:0] j);
        case(j)
            0:return 89;1:return 75;2:return 50;3:return 18;
            4:return -18;5:return -50;6:return -75;default:return -89;
        endcase
    endfunction
    logic [3:0] progress;

    wire reading = inverse || (progress>=1 && progress<=7);
    wire writing = progress>=1 && progress<=8 && !reset;
`ifndef SYNTHESIS
    always_ff @(posedge clk) if(!reset && (writing || quant))
        assert (step<=560 && step[1:0]==0);
`endif
    wire [2:0] column = progress[2:0]-1'b1;
    wire [2:0] load_row = inverse ? 0 : progress[2:0];
    always_ff @(posedge clk) begin
        if(reset) progress<=0;
        else if(inverse)progress<=1;
        else if(writing)progress<=progress+1'b1;
    end
    // UV13. Bank and reciprocal have settled by DIFF. Capture locally
    // before the SCALE, QUANT and INVERSE fanout.
    logic [11:0] uvstep13;
    logic [17:0] reciprocal13;
    always_ff @(posedge clk)if(difference)begin
        uvstep13<=step;
        reciprocal13<=reciprocal;
    end
    // A row is read at INVERSE+n. Reconstructed data is written at
    // INVERSE+n+4, after the dequant, tap, horizontal and clip stages.
    // Loads can occur while reset is held. Only the inverse pipe resets.
    logic [2:0] wr13;
    logic [2:0] col13a,col13b,col13c;
    always_ff @(posedge clk)begin
        wr13<=reset ? 0 : {wr13[1:0],writing};
        col13a<=column;
        col13b<=col13a;
        col13c<=col13b;
    end
    wire put13=wr13[2] && !reset;
    wire [2:0] coord=ref_load ? ref_addr[2:0] : col13c;
    wire feed13=ref_load || put13;
    // Three extra projection clocks. External loads update loaded_mean
    // on the original edge and are visible to visits four clocks later.
    logic [2:0] present13,first13,loadend13;
    logic [2:0] tapaddr13;
    logic [AW-1:0] addr13a,addr13b,addr13c;
    always_ff @(posedge clk)begin
        present13<={present13[1:0],feed13};
        first13<={first13[1:0],coord==0};
        loadend13<={loadend13[1:0],ref_load && coord==7};
        addr13a<=ref_addr[AW+2:3];addr13b<=addr13a;addr13c<=addr13b;
        tapaddr13<=coord;
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk)begin
        if(!reset && commit)assert(!put13 && !writing && wr13==0 && present13==0);
        if(visit)assert(!(loadend13[0] && addr13a==ordinal) &&
                         !(loadend13[1] && addr13b==ordinal) &&
                         !(loadend13[2] && addr13c==ordinal));
        if(!reset && (rd39||wr39))assert(!reading && !put13 && !dump && !ref_load && !visit && !commit);
        if(!reset && ref_load)assert(!put13 && !writing && !reading);
    end
`endif
    wire [25:0] benefit[0:3];
`ifdef PRICING6_SWEEP
    logic [2:0] uvmin;
    initial if(!$value$plusargs("uvmin=%d",uvmin))uvmin=3'd2;
`else
    localparam logic [2:0] uvmin=3'd2;
`endif
    assign gain=(benefit[0]+benefit[1])+(benefit[2]+benefit[3]);
    for(genvar c=0;c<2;c++)begin: uv
        (* syn_ramstyle="block_ram" *) logic [39:0] projection[0:BLOCKS-1];
        wire [63:0] old;
        assign dump_uv[64*c+:64]=old;
        logic [39:0] src,previous;
        logic signed [19:0] projected[0:1];
        logic [13:0] total;
        wire [63:0] pixels;
        wire [63:0] feedback=ref_load ? ref_color[64*c+:64] : pixels;

        wire [19:0] next_x,next_y;
        always_ff @(posedge clk)begin
            if(visit)begin previous<=projection[ordinal];src<=moment[40*c+:40];end
            if(loadend13[2])projection[addr13c]<={next_x,next_y};
            else if(commit)projection[ordinal]<={projected[1],projected[0]};
        end
        wire we39=wr39 && plane39==c;
        banks13 #(.W(64)) pixels13(.clk,.re(rd39||dump||reading),.we(we39||ref_load||put13),
             .ra(rd39 ? addr39 : dump ? ref_addr : {ordinal,load_row}),
             .wa(wr39 ? addr39 : ref_load ? ref_addr : {ordinal,col13c}),.wd(wr39 ? wd39 : feedback),.q(old));
        wire signed [19:0] dequant[0:1];
        for(genvar k=0;k<2;k++)begin: axis
            localparam int IDX=2*c+k;
            logic signed [20:0] diff;
            logic signed [7:0] level;
            logic [15:0] rounded;
            logic neg;
            wire signed [19:0] observed=src[20*k+:20], refval=previous[20*k+:20];
            wire [20:0] magnitude=diff[20] ? -diff : diff;
            wire [33:0] product=rounded*reciprocal13;
            wire [9:0] mag=product[33:24];
            wire signed [7:0] clipped=int'(mag)>LIMIT ? 8'(LIMIT) : $signed(mag[7:0]);
            always_ff @(posedge clk)begin
                if(difference)diff<=21'(observed)-(key ? 21'sd0 : 21'(refval));
                if(scale)begin
                    neg<=diff[20];
                    rounded<=
                              16'(magnitude>>6)+(16'(uvstep13)>>1);
                end
                if(quant)level<=omit || int'(mag)<(key ? int'(uvmin) : 1) ? 0 : neg ? -clipped : clipped;
            end
            wire signed [7:0] retained=key || keep[IDX] ? level : 0;
            assign ac[8*IDX+:8]=retained;
            assign candidates[8*IDX+:8]=level;
            assign projections[12*IDX+:12]=diff[20:9];
            wire signed [12:0] scaled=retained*$signed({1'b0,uvstep13[9:2]});
            assign dequant[k]=20'(scaled)<<<2;
            // Same score units as luma, 1/64 MSE. Score available by RDO done.
            wire [19:0] absval=dequant[k][19] ? -dequant[k] : dequant[k];
            wire [16:0] dq=absval[19:3];
            wire [16:0] twice=17'(magnitude>>8);
            assign benefit[IDX]=twice>dq ? 26'(twice-dq)*26'(dq) : 0;
        end
        logic signed [19:0] d;
        logic signed [11:0] half_ac;
        logic signed [12:0] hx_ac;
        logic [63:0] old_a,old_b;
        logic signed [19:0] vertical,vertical_b;
        logic [63:0] clipped13;
        assign pixels=clipped13;
        always_ff @(posedge clk)begin
            if(inverse)begin
                d<=$signed(dc[c*11+:11])*$signed({1'b0,uvstep13});
                half_ac<=$signed(dequant[0][12:1]);
                hx_ac<=$signed(dequant[1][12:0]);
            end
            old_a<=old;old_b<=old_a;
            vertical<=half_ac*tap(column);
            vertical_b<=vertical;
        end
        logic signed [19:0] horizontal[0:3];
        logic signed [8:0] pair_delta[0:3];
        logic signed [16:0] weighted[0:3];
        for(genvar j=0;j<4;j++)begin: mirror
            localparam logic signed [7:0] K=tap(3'(j));
            always_ff @(posedge clk)begin
                horizontal[j]<=hx_ac*K;
                pair_delta[j]<=$signed({1'b0,feedback[8*j+:8]})-
                                $signed({1'b0,feedback[8*(7-j)+:8]});
                weighted[j]<=pair_delta[j]*K;
            end
        end
        for(genvar i=0;i<8;i++)begin: cols
            localparam int MIRROR=i<4 ? i : 7-i;
            wire signed [27:0] contribution=i<4 ? 28'(horizontal[MIRROR]) : -28'(horizontal[MIRROR]);
            wire signed [27:0] hx=28'(d)*28'sd64+contribution+28'sd64;
            logic signed [20:0] rounded13;
            wire signed [27:0] sum=28'(rounded13)*28'sd64+28'(vertical_b)+28'sd1024;
            wire [7:0] ref_px=key ? predictor[c*8+:8] : old_b[i*8+:8];
            wire signed [16:0] val=$signed({9'd0,ref_px})+17'(sum>>>11);
            always_ff @(posedge clk)begin
                rounded13<=21'(hx>>>7);
                clipped13[i*8+:8]<=val<0 ? 0 : val>255 ? 255 : val[7:0];
            end
        end
        wire [8:0] pair13[0:3];
        for(genvar i=0;i<4;i++)begin: adds
            assign pair13[i]=9'(feedback[16*i+:8])+9'(feedback[16*i+8+:8]);
        end
        wire [10:0] row_sum=(11'(pair13[0])+11'(pair13[1]))+(11'(pair13[2])+11'(pair13[3]));
        logic [10:0] row13;
        logic signed [19:0] yprod13,ysum,xsum;
        always_ff @(posedge clk)begin
            row13<=row_sum;
            yprod13<=$signed({1'b0,row13})*tap(tapaddr13);
            ysum<=yprod13;
            xsum<=(20'(weighted[0])+20'(weighted[1]))+(20'(weighted[2])+20'(weighted[3]));
        end
        wire [13:0] next_total=(coord==0 ? 14'd0 : total)+14'(row_sum);
        assign next_y=(first13[2] ? 20'd0 : projected[0])+ysum;
        assign next_x=(first13[2] ? 20'd0 : projected[1])+xsum;
        assign loaded_mean[c*8+:8]=8'((next_total+14'd32)>>6);
        for(genvar j=0;j<8;j++)begin: rows
            logic [63:0] held;
            always_ff @(posedge clk)if(put13 && col13c==j)held<=pixels;
            assign result[512*c+64*j+:64]=held;
        end
        always_ff @(posedge clk)begin
            if(feed13)total<=next_total;
            if(present13[2])begin
                projected[0]<=next_y;projected[1]<=next_x;
            end
        end
        assign avg[c*8+:8]=8'((total+14'd32)>>6);
    end
endmodule
