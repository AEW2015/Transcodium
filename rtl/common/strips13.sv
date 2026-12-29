`timescale 1ns/1ps
// Compact the new IDs only. Issue each plane's jobs in ID order to one
// shared scorer. An input beat supplies the requested 9 reference and
// 4 source bytes. Address arithmetic uses signed pixel coordinates.
// Source pixels are irrelevant for halo rows and padded cells.
// LEAD=1 is the independent memory request sequencer. Issue the first
// address during the scorer reset beat. LEAD=0 retires received samples.
module strips13 #(parameter bit LEAD=0)(
    input wire clk,reset,start,
    input wire [2:0] phase,
    input wire insert,
    input wire [4:0] offer_id,
    input wire [13:0] offer_mv,
    input wire batch_end,
    input wire [103:0] pixels,
    input wire valid,
    output wire request,
    output logic [1:0] plane,
    output wire signed [9:0] ref_x,ref_y,src_x,src_y,
    output wire src_visible,
    output wire [127:0] word_out,
    output wire send,
    output wire [4:0] sample_id
);
    localparam [1:0] BUILD=0,HEADER=1,DATA=2;
    logic [1:0] state;
    logic [18:0] queue[0:31];
    logic [5:0] count;
    logic [4:0] ix,last_ix,row;
    logic [1:0] strip;
    logic [4:0] col;
    logic [3:0] y;
    logic [8:0] x_base,y_base;
    wire [18:0] record=queue[ix];
    assign sample_id=record[18:14];
    wire signed [6:0] vx=record[6:0],vy=record[13:7];
    wire luma=plane==0;
    wire [1:0] fx=luma?{vx[0],1'b0}:vx[1:0];
    wire [1:0] fy=luma?{vy[0],1'b0}:vy[1:0];
    wire signed [9:0] ix_offset=luma?{{4{vx[6]}},vx[6:1]}:{{5{vx[6]}},vx[6:2]};
    wire signed [9:0] iy_offset=luma?{{4{vy[6]}},vy[6:1]}:{{5{vy[6]}},vy[6:2]};
    assign src_x=$signed({1'b0,luma?x_base:x_base>>1})+$signed({6'b0,strip,2'b00});
    wire fast24=fy==0 && (!luma || strip!=0);
    wire [4:0] row24=fast24 ? row+5'd5 : row;
    assign src_y=$signed({1'b0,luma?y_base:y_base>>1})+$signed({5'b0,row24})-10'sd5;
    assign ref_x=src_x+ix_offset-10'sd2;
    assign ref_y=src_y+iy_offset+(fast24 ? 10'sd0 : 10'sd3);
    assign src_visible=row24>=5&&y_base<240;
    wire end_strip=strip==(luma?2:0);
    wire end_row=row24==(luma?20:12);
    wire last=end_strip&&end_row;
    wire clear=state==HEADER;
    assign request=state==DATA||(LEAD&&state==HEADER);
    assign send=clear||(request&&valid);
    assign word_out={8'd0,fast24,clear,last,src_visible,row24==0,fy,fx,plane,sample_id,pixels};
    wire [5:0] total=count+6'(insert);
    always_ff @(posedge clk)begin
        if(insert)queue[count[4:0]]<={offer_id,offer_mv};
        if(reset||start)begin
            state<=BUILD;count<=0;ix<=0;row<=0;plane<=0;strip<=0;
            col<=0;y<=0;x_base<=0;y_base<=0;last_ix<=0;
        end else case(state)
            BUILD:begin
                count<=total;
                if(batch_end)begin
                    count<=0;ix<=0;plane<=0;strip<=0;row<=0;
                    x_base<={col,4'b0};y_base<={1'b0,y,4'b0};
                    if(phase==0||phase==3||phase==4)begin
                        if(col==19)begin
                            col<=0;
                            if(y==15||(y==14&&phase==3))y<=0;
                            else y<=y+1'b1;
                        end else col<=col+1'b1;
                    end
                    if(total!=0)begin
                        state<=HEADER;last_ix<=total[4:0]-1'b1;
                    end
                end
            end
            HEADER:begin state<=DATA;if(LEAD&&valid)row<=1;end
            DATA:if(valid)begin
                if(!end_row)row<=row+1'b1;
                else begin
                    row<=0;
                    if(!end_strip)strip<=strip+2'd2;
                    else begin
                        strip<=0;
                        if(ix!=last_ix)ix<=ix+1'b1;
                        else begin
                            ix<=0;
                            if(plane==2)state<=BUILD;
                            else plane<=plane+1'b1;
                        end
                    end
                end
            end
            default:state<=BUILD;
        endcase
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset)begin
        if(insert)assert(count<32&&state==BUILD);
        if(batch_end)assert(state==BUILD);
        if(request)assert(plane<=2&&ix<=last_ix);
    end
`endif
endmodule
