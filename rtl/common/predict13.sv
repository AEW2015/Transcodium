`timescale 1ns/1ps
// Consume all 320 vectors in raster order. Fetch 136 nine-pixel rows
// per cell, then present eight 48-byte writes in the tile's SB order.
// Shared reference bus must preserve order. ref_load is always accepted.
module predict13(
 output wire [5:0] pred_cmd,
 input wire pred_done_word,
 input wire [31:0] pred_pixels,
 input wire clk,reset,
 input wire mv_valid,
 output wire mv_ready,
 input wire [8:0] mv_addr,
 input wire [14:0] mv_data,
 output wire req_valid,
 input wire req_ready,
 output logic [1:0] req_plane,
 output wire signed [9:0] req_x,req_y,
 input wire rsp_valid,
 output wire rsp_ready,
 input wire [127:0] rsp_data,
 output wire ref_load,
 output wire [12:0] ref_addr,
 output wire [255:0] ref_y,
 output wire [127:0] ref_color,
 output wire done
);
 localparam [1:0] IDLE=0,READ=1,WRITE=2;
 logic [1:0] state;
 logic [4:0] col;
 logic [3:0] row;
 logic [2:0] out_row;
 logic signed [6:0] dx,dy;
 logic [1:0] tx_strip,rx_strip,rx_plane;
 logic [4:0] tx_line,rx_line;
 logic issued;
 assign mv_ready=state==IDLE;
 wire launch=mv_valid&&mv_ready;
 assign req_valid=state==READ&&!issued;
 assign rsp_ready=state==READ;
 wire tx=req_valid&&req_ready;
 wire rx=rsp_valid&&rsp_ready;
 wire luma=req_plane==0;
 wire signed [9:0] ox=luma?{{4{dx[6]}},dx[6:1]}:{{5{dx[6]}},dx[6:2]};
 wire signed [9:0] oy=luma?{{4{dy[6]}},dy[6:1]}:{{5{dy[6]}},dy[6:2]};
 wire signed [9:0] bx=luma?{1'b0,col,4'd0}:{2'b0,col,3'd0};
 wire signed [9:0] by=luma?{2'b0,row,4'd0}:{3'b0,row,3'd0};
 assign req_x=bx+ox+$signed({6'd0,tx_strip,2'b00})-10'sd2;
 assign req_y=by+oy+$signed({5'd0,tx_line})-10'sd2;
 wire [1:0] px=rx_plane==0?{dx[0],1'b0}:dx[1:0];
 wire [1:0] py=rx_plane==0?{dy[0],1'b0}:dy[1:0];
 assign pred_cmd={rx,rx_line==0,px,py};
 wire valid=pred_done_word;
 wire [31:0] pixels=pred_pixels;
 logic [7:0] meta0,meta1;
 logic [1:0] plane,strip;
 logic [3:0] line_idx;
 always_ff @(posedge clk)begin
    meta1<=meta0;
    {plane,strip,line_idx}<=meta1;
 end
 wire [3:0] bank=plane==0?{1'b0,line_idx[3],strip}:{2'b10,plane[1],strip[0]};
 wire [2:0] index=line_idx[3]?~line_idx[2:0]:line_idx[2:0];
 wire [31:0] word[0:11];
 for(genvar i=0;i<12;i++)begin:pack
    (* ram_style="distributed" *) logic [31:0] ram[0:7];
    always_ff @(posedge clk)if(valid&&bank==i)ram[index]<=pixels;
    assign word[i]=ram[out_row];
    if(i<4)begin
       for(genvar j=0;j<4;j++)begin
          assign ref_y[(4*i+j)*16+:16]={word[i+4][8*j+:8],word[i][8*j+:8]};
       end
       assign ref_color[i*32+:32]=word[i+8];
    end
 end
 wire [4:0] sb={1'b0,row[3:2],2'b0}+{3'd0,row[3:2]}+{2'd0,col[4:2]};
 assign ref_addr={1'b0,sb,row[1],col[1],row[0],col[0],out_row};
 assign ref_load=state==WRITE;
 assign done=ref_load&&out_row==7&&row==15&&col==19;
 always_ff @(posedge clk)begin
    if(reset)begin state<=IDLE;row<=0;col<=0;out_row<=0;end
    else if(launch)begin
       state<=READ;dx<=mv_data[6:0];dy<=mv_data[13:7];
       issued<=0;tx_strip<=0;tx_line<=0;req_plane<=0;
       rx_strip<=0;rx_line<=0;rx_plane<=0;
    end else begin
       if(tx)begin
         if(tx_line==(luma?20:12))begin
            tx_line<=0;
            if(tx_strip==(luma?3:1))begin
               tx_strip<=0;
               if(req_plane==2)issued<=1;
               else req_plane<=req_plane+1'b1;
            end else tx_strip<=tx_strip+1'b1;
         end else tx_line<=tx_line+1'b1;
       end
       if(rx)begin
         meta0<={rx_plane,rx_strip,rx_line[3:0]-4'd5};
         if(rx_line==(rx_plane==0?20:12))begin
            rx_line<=0;
            if(rx_strip==(rx_plane==0?3:1))begin
               rx_strip<=0;rx_plane<=rx_plane+1'b1;
            end else rx_strip<=rx_strip+1'b1;
         end else rx_line<=rx_line+1'b1;
       end
       if(valid&&plane==2&&strip==1&&line_idx==7)state<=WRITE;
       if(ref_load)begin
         out_row<=out_row+1'b1;
         if(out_row==7)begin
            state<=IDLE;
            if(col==19)begin row<=row+1'b1;col<=0;end
            else col<=col+1'b1;
         end
       end
    end
 end
`ifndef SYNTHESIS
 always_ff @(posedge clk)if(!reset)begin
   if(launch)assert(mv_addr==20*row+9'(col));
   if(valid)assert(plane<3&&(plane==0||line_idx<8));
   if(rsp_valid)assert(state==READ);
   if(ref_load)assert(ref_addr<2560&&issued);
 end
`endif
endmodule
