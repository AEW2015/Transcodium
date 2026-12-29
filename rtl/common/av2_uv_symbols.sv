`timescale 1ns/1ps
// AC-bearing 8x8 DCT_DCT planes only. Positions 1..14 in triangular
// scan order. AC levels must be in -5..5. Sign and Rice extension of
// a nonzero DC follow in the caller. Each token uses the adaptive ROM.
module av2_uv_symbols (
    input wire clk,reset,start,ready,v_plane,
    input wire [111:0] ac,
    input wire [9:0] dc_mag,
    output wire valid,last,
    output logic literal,
    output logic [3:0] symbol,
    output logic [4:0] nsym,
    output logic [7:0] cdf_row
);
    typedef enum logic [2:0] {IDLE,EOB,OFFSET,BASE,BR,SIGN} phase_t;
    phase_t phase;
    logic [3:0] tail,first,pos,hi,lo;
    logic [1:0] bit_no;
    logic [14:0] nz;
    wire [7:0] data [0:14];
    wire [7:0] mag [0:14];
    wire [2:0] bounded [0:14];
    wire [1:0] capped [0:14];
    assign data[0]=0;
    for(genvar i=0;i<15;i++) begin : scan
        if(i>0) assign data[i]=ac[8*(i-1)+:8];
        assign mag[i]=data[i][7] ? -data[i] : data[i];
        assign bounded[i]=mag[i][2:0];
        assign capped[i]=mag[i]>=3 ? 2'd3 : mag[i][1:0];
        assign nz[i]=|data[i];
    end
    always_comb begin
        hi=0; lo=0;
        for(int k=1;k<15;k++) if(nz[k]) hi=4'(k);
        for(int k=14;k>0;k--) if(nz[k]) lo=4'(k);
    end
    // Neighbours at east, south and southeast all follow the current
    // position in triangular scan order, so their levels are available.
    wire [3:0] small_sum [0:14],big_sum [0:14];
    for(genvar d=0;d<=4;d++) begin : diagonal
        for(genvar u=0;u<=d;u++) begin : col
            localparam int I=d*(d+1)/2+u;
            localparam int S=I+d+1, E=S+1, SE=E+d+2;
            if(d<4) begin
                assign small_sum[I]=4'(capped[S])+4'(capped[E])+(d<3 ? 4'(capped[SE]) : 0);
                assign big_sum[I]=4'(bounded[S])+4'(bounded[E])+(d<3 ? 4'(bounded[SE]) : 0);
            end else begin
                assign small_sum[I]=0;
                assign big_sum[I]=0;
            end
        end
    end
    function automatic [1:0] ctx(input [3:0] sum);
        ctx=sum>4 ? 2'd3 : 2'((sum+4'd1)>>1);
    endfunction
    wire [3:0] group_id=tail<2 ? 1 : tail<4 ? 2 : tail<8 ? 3 : 4;
    wire [3:0] amount=mag[pos]>3 ? 4'd3 : mag[pos][3:0];
    assign valid=phase!=IDLE && (phase!=SIGN || nz[pos]);
    assign last=phase==SIGN && pos==first;
    always_comb begin
        cdf_row=0; nsym=2; literal=0; symbol=0;
        case(phase)
            EOB: begin cdf_row=117; nsym=7; symbol=group_id; end
            OFFSET: begin
                cdf_row=63;
                symbol={3'd0,tail[bit_no]};
                literal=4'(bit_no)+2!=group_id;
            end
            BASE: begin
                if(pos==0) begin
                    cdf_row=8'd121+{5'd0,v_plane,ctx(big_sum[0])};
                    nsym=6; symbol=dc_mag>5 ? 4'd5 : dc_mag[3:0];
                end else if(pos==tail) begin
                    cdf_row=pos<=8 ? 119 : 120;
                    nsym=3; symbol=amount-1'b1;
                end else begin
                    cdf_row=8'd129+{5'd0,v_plane,ctx(small_sum[pos])};
                    nsym=4; symbol=amount;
                end
            end
            BR: begin
                cdf_row=8'd137+8'(ctx(big_sum[pos]));
                nsym=4; symbol=mag[pos][3:0]-4'd3;
            end
            SIGN: begin literal=1;symbol={3'd0,data[pos][7]}; end
            default: ;
        endcase
    end
    always_ff @(posedge clk) begin
        if(reset) phase<=IDLE;
        else if(start) begin
            tail<=hi; first<=lo; pos<=hi; phase<=EOB;
        end else if(ready) case(phase)
            EOB: begin bit_no<=group_id[1:0]-2'd2;phase<=tail==1 ? BASE : OFFSET; end
            OFFSET: begin bit_no<=bit_no-1'b1; if(bit_no==0)phase<=BASE; end
            BASE: if(pos==0) begin phase<=SIGN;pos<=tail;end
                  else if(mag[pos]>=3) phase<=BR;
                  else pos<=pos-1'b1;
            BR: begin pos<=pos-1'b1;phase<=BASE;end
            SIGN: if(last) phase<=IDLE; else pos<=pos-1'b1;
            default: ;
        endcase
    end
endmodule
