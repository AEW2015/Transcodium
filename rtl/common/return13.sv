`timescale 1ns/1ps
// Read the two mirrored luma rows and UV rows of horizontally adjacent
// cells from idle tile memories. No additional reference frame external
// to the FPGA. All writes are aligned 16-byte groups in planar 320x256.
module return13(
 input wire clk,reset,start,
 output wire dump,
 output wire [12:0] dump_addr,
 input wire [255:0] dump_y,
 input wire [127:0] dump_uv,
 output wire load_valid,
 input wire load_ready,
 output logic [13:0] load_addr,
 output logic [127:0] load_data,
 output wire done
);
 logic active;
 logic [3:0] pair_no,row;
 logic [2:0] beat,phase;
 logic [127:0] lower,uv0,uv1;
 wire [4:0] sb={1'b0,row[3:2],2'b0}+{3'd0,row[3:2]}+{2'd0,pair_no[3:1]};
 assign dump=active&&(phase==0||phase==2);
 assign dump_addr={1'b0,sb,row[1],pair_no[0],row[0],phase[1],beat};
 wire [7:0] y={row,1'b0,beat};
 wire [7:0] bottom={row,1'b1,~beat};
 wire [6:0] cy={row,beat};
 wire [13:0] top_addr=14'd8192+20*14'(y)+14'({pair_no,1'b0});
 wire [13:0] bot_addr=14'd8192+20*14'(bottom)+14'({pair_no,1'b0});
 wire [13:0] u_addr=14'd13312+10*14'(cy)+14'(pair_no);
 wire [127:0] upper,second;
 for(genvar j=0;j<16;j++)begin
   assign upper[8*j+:8]=dump_y[16*j+:8];
   assign second[8*j+:8]=dump_y[16*j+8+:8];
 end
 assign load_valid=active&&phase!=0;
 assign done=load_valid&&load_ready&&phase==6&&row==15&&pair_no==9&&beat==7;
 always_comb begin
   case(phase)
     1:begin load_addr=top_addr;load_data=upper;end
     2:begin load_addr=bot_addr;load_data=lower;end
     3:begin load_addr=top_addr+1'b1;load_data=upper;end
     4:begin load_addr=bot_addr+1'b1;load_data=lower;end
     5:begin load_addr=u_addr;load_data={uv1[63:0],uv0[63:0]};end
     default:begin load_addr=u_addr+14'd1280;load_data={uv1[127:64],uv0[127:64]};end
   endcase
 end
 always_ff @(posedge clk)begin
    if(reset||start)begin
       active<=start&&!reset;pair_no<=0;row<=0;beat<=0;phase<=0;
    end else if(active&&(!load_valid||load_ready))begin
       if(phase==1||phase==3)lower<=second;
       if(phase==1)uv0<=dump_uv;
       if(phase==3)uv1<=dump_uv;
       if(phase!=6)phase<=phase+1'b1;
       else begin
         phase<=0;beat<=beat+1'b1;
         if(beat==7)begin
           if(pair_no==9)begin pair_no<=0;row<=row+1'b1;end
           else pair_no<=pair_no+1'b1;
         end
         if(done)active<=0;
       end
    end
 end
endmodule
