`timescale 1ns/1ps
// Pipelined companion to reach13. Same SAD, ties and grid as integer10.
// Hide its scan behind the longer proposal search using four lanes and the center13 shared RAM.
module iscan13(
    output wire [1:0] bank_id,origin_id,
    output wire [5:0] write_line,ix,iy,
    output wire load,iread,
    input wire [175:0] stripe,
    input wire clk,reset,in_valid,row_start,
    input wire [127:0] in_data,
    output wire in_ready,out_valid,
    input wire out_ready,
    output wire signed [5:0] dx,dy,
    output wire [15:0] sad
);
    localparam integer LANES=4;
    localparam [2:0] SRC=0,LOAD=1,SCAN=2,DRAIN=3,HOLD=4;
    logic [2:0] state;
    logic [127:0] cur[0:15];
    logic [1:0] origin,bank;
    logic [5:0] line_no,top,left,last_y;
    logic [3:0] line_idx;
    logic full,fine,west;
    logic [4:0] delay_count;
    logic [33:0] best;
    function automatic [1:0] advance(input [1:0] b);
        advance=b==2?0:b+1'b1;
    endfunction
    function automatic [5:0] mag(input [5:0] p);
        mag=p>16?p-16:16-p;
    endfunction
    assign in_ready=state==SRC || state==LOAD;
    assign out_valid=state==HOLD;
    assign dx=$signed(best[5:0]-6'd16);
    assign dy=$signed(best[11:6]-6'd16);
    assign sad=best[33:18];
    wire [5:0] y=top+{2'b0,line_idx};
    assign bank_id=bank;
    assign origin_id=origin;
    assign write_line=line_no;
    assign ix=left;
    assign iy=y;
    assign load=!reset && state==LOAD && in_valid;
    assign iread=state==SCAN;
    logic [127:0] s0,s1,s2;
    logic [8:0] start_pipe;
    logic [9:0] end_pipe;
    logic [5:0] group_top,group_left;
    always_ff @(posedge clk)begin
        s0<=cur[line_idx];s1<=s0;s2<=s1;
        start_pipe<=reset?0:{start_pipe[7:0],state==SCAN&&line_idx==0};
        end_pipe<=reset?0:{end_pipe[8:0],state==SCAN&&line_idx==15};
        // The next group ends sixteen clocks later, after the current
        // coordinates and accumulated SAD have entered the rank registers.
        if(state==SCAN&&line_idx==15)begin
            group_top<=top;group_left<=left;
        end
    end
    wire [33:0] rank[0:LANES-1];
    for(genvar l=0;l<LANES;l++)begin: lane
        logic signed [8:0] delta[0:15];
        logic [7:0] abs_d[0:15];
        logic [8:0] pair[0:7];
        logic [9:0] quad[0:3];
        logic [10:0] octet[0:1];
        logic [11:0] row;
        logic [15:0] acc;
        wire [127:0] other=fine?stripe[8*l+:128]:stripe[16*l+:128];
        for(genvar i=0;i<16;i++)begin: pixel
            always_ff @(posedge clk)begin
                delta[i]<=$signed({1'b0,s2[8*i+:8]})-$signed({1'b0,other[8*i+:8]});
                abs_d[i]<=delta[i][8]?-delta[i][7:0]:delta[i][7:0];
            end
        end
        always_ff @(posedge clk)begin
            for(integer i=0;i<8;i++)pair[i]<=abs_d[i*2]+abs_d[i*2+1];
            for(integer i=0;i<4;i++)quad[i]<=pair[i*2]+pair[i*2+1];
            for(integer i=0;i<2;i++)octet[i]<=quad[i*2]+quad[i*2+1];
            row<=octet[0]+octet[1];
            acc<=(start_pipe[8]?16'b0:acc)+{4'b0,row};
        end
        wire [5:0] x=group_left+(fine?6'(l):6'(2*l));
        wire invalid=x>32 || (fine && (l>2 || (l==2&&west)));
        assign rank[l]=invalid?'1:{acc,mag(x)+mag(group_top),group_top,x};
    end
    // Serial minimum. The accumulator produces at most six candidates
    // per sixteen scan clocks, so there is no priority comparator chain.
    logic [33:0] pending[0:LANES-1];
    always_ff @(posedge clk)begin
        if(reset || state==SRC)begin
            best<='1;
            for(integer i=0;i<LANES;i++)pending[i]<='1;
        end else begin
            if(pending[0]<best)best<=pending[0];
            if(end_pipe[9])begin
                for(integer i=0;i<LANES;i++)pending[i]<=rank[i];
            end else begin
                for(integer i=1;i<LANES;i++)pending[i-1]<=pending[i];
                pending[LANES-1]<='1;
            end
        end
    end
    always_ff @(posedge clk)begin
        if(reset)begin
            state<=SRC;line_idx<=0;origin<=0;top<=0;left<=0;line_no<=0;fine<=0;
        end else case(state)
            SRC: if(in_valid)begin
                cur[line_idx]<=in_data;
                if(line_idx==0)begin
                    full<=row_start;
                    bank<=row_start?0:origin;
                    origin<=row_start?0:advance(origin);
                end
                if(line_idx==15)begin state<=LOAD;line_no<=0;end
                line_idx<=line_idx+1'b1;
            end
            LOAD: if(in_valid)begin
                if(full)bank<=advance(bank);
                if(!full || bank==2)begin
                    if(line_no==47)begin
                        state<=SCAN;top<=0;left<=0;fine<=0;
                    end else line_no<=line_no+1'b1;
                end
            end
            SCAN: begin
                line_idx<=line_idx+1'b1;
                if(line_idx==15)begin
                    if(!fine && left+6'(2*LANES)<=32)left<=left+6'(2*LANES);
                    else if(!fine&&top<32)begin top<=top+2;left<=0;end
                    else if(fine&&top<last_y)top<=top+1'b1;
                    else begin state<=DRAIN;delay_count<=17;end
                end
            end
            DRAIN: if(delay_count!=0)delay_count<=delay_count-1'b1;
                   else if(fine)state<=HOLD;
                   else begin
                       fine<=1;west<=best[5:0]==0;
                       top<=best[11:6]==0?0:best[11:6]-1'b1;
                       last_y<=best[11:6]==32?32:best[11:6]+1'b1;
                       left<=best[5:0]==0?0:best[5:0]-1'b1;
                       state<=SCAN;
                   end
            HOLD: if(out_ready)state<=SRC;
            default:state<=SRC;
        endcase
    end
`ifndef SYNTHESIS
    initial assert(LANES>=4 && LANES<=6);
    always_ff @(posedge clk)if(!reset&&state==SCAN)assert(y<48 && left<=32);
`endif
endmodule
