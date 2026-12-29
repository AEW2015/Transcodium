`timescale 1ns/1ps
// Autonomous Half2 extension. The surrounding Foil core grants the existing
// pixel store and tile prediction ports from start to done, before FEED.
module engine42(
 input wire clk,reset,start,input wire mv_write,input wire [8:0] mv_addr,input wire [13:0] mv_data,
 output wire req_valid,input wire req_ready,output wire [1:0] req_kind,req_plane,
 output wire signed [9:0] req_x,req_y,src_x,src_y,
 input wire rsp_valid,input wire [167:0] rsp_data,
 output wire dump,input wire [255:0] dump_y,
 output wire load,write_mv,output wire [8:0] cell_write,output wire [13:0] new_mv,
 output wire [12:0] ref_addr,output wire [255:0] ref_y,output wire [127:0] ref_uv,
 output wire done
);
 typedef enum logic[3:0] {IDLE,RANK,BASE,WEST,EAST,SOUTH,ISSUE,SAMPLES,GO,WAIT_PICK,LABEL,POP} state_t;
 state_t state;
 wire ranking=start||state==RANK;
 wire valid,last_stencil,offer,rank_done;
 wire [8:0] first;wire [3:0] run_length;
 logic [8:0] rank_cell,origin;
 logic [4:0] pos;
 logic [4:0] bx,by,rank_x;
 logic [3:0] length,block_count;
 logic [13:0] center,previous,east,south;
 logic has_east,has_south;
 wire [8:0] after_run=origin+9'(length);
 wire [8:0] west_idx=bx!=0?origin-1'b1:origin==0?9'd0:origin-9'd20;
 wire [8:0] index42=state==BASE?origin:state==WEST?west_idx:state==EAST?after_run:
       state==SOUTH?origin+9'd20:rank_cell;
 (* ram_style="distributed" *) logic [13:0] field[0:319];
 wire [13:0] entry=field[index42],adjacent=field[rank_cell+1'b1];
 always_ff @(posedge clk)begin
   if(mv_write||state==LABEL)field[state==LABEL?origin+9'(block_count):mv_addr]<=state==LABEL?picked:mv_data;
 end
 wire [63:0] four_src,four_pred;
 wire [7:0] source;
 wire [55:0] pixels;
 wire [1:0] plane,side;
 wire [3:0] col;
 wire first_row,emit,last;
 wire [2:0] xmode,ymode;
 wire [11:0] read_addr;
 port42 rows(.clk,.reset,.start(start||state==ISSUE),.rank(ranking),.xcell(bx),.ycell(by),.length,.center,
    .send(req_valid),.ready(req_ready),.take(rsp_valid),.data(rsp_data),.kind(req_kind),.channel(req_plane),
    .req_x,.req_y,.src_x,.src_y,.dump,.dump_y,.read_addr,.valid,.done(last_stencil),
    .four_src,.four_pred,.source,.pixels,.plane,.col,.first_row,.emit,.last,.xmode,.ymode);
 rank42 priorities(.clk,.reset,.valid(valid&&ranking),.src(four_src),.pred(four_pred),
    .mv(entry),.next_mv(adjacent),.end_row(rank_x==19),.offer,.first,.length(run_length),.take(state==RANK),.done(rank_done));
 wire selected,ready,out_valid;
 wire [13:0] picked;
 wire [71:0] result;
 wire [224:0] distortion;
 kernel42 kernel(.clk,.reset,.in_valid(valid&&state==SAMPLES),.emit,.first_row,.last,.plane,.col,
     .xmode,.ymode,.pixels,.source,.clear(state==ISSUE),.start(state==GO),
     .center,.previous,.east,.south,.has_east,.has_south,.length,.done(selected),.picked,.out_valid,
     .result,.ready,.side,.distortion);
 // Buffer one held run in eight lane banks. Writing one nine-way result
 // per clock permits reading eight adjacent selected samples per clock.
 logic [11:0] position;
 logic [2:0] phase42,slot,row;
 logic busy,complete;
 logic [4:0] held_x,held_y;
 logic [8:0] held_first;
 logic [3:0] held_length;
 logic [13:0] held_mv;
 logic [3:0] choice;
 wire [8:0] offset=9'(slot)*9'd48;
 wire [5:0] line42a={2'd0,row,1'b0};
 wire [5:0] address=phase42==0?line42a:
       phase42==1?line42a+1'b1:phase42==2?6'd30-line42a:phase42==3?6'd31-line42a:
       phase42==4?6'd32+6'(row):6'd40+6'(row);
 wire [8:0] ra=offset+9'(address);
 wire [63:0] word;
 for(genvar g=0;g<8;g++)begin:planes
    (* ram_style="block" *) logic [71:0] storage[0:383];
    logic [71:0] q;
    always_ff @(posedge clk)begin
       if(out_valid&&position[2:0]==3'(g))storage[position[11:3]]<=result;
       if(busy)q<=storage[ra];
`ifndef SYNTHESIS
       if(busy&&out_valid&&position[2:0]==3'(g))assert(position[11:3]<offset);
`endif
    end
    assign word[g*8+:8]=q[{choice,3'd0}+:8];
 end
 logic [63:0] upper[0:1],lower[0:1],u;
 for(genvar g=0;g<16;g++)begin:pack
    assign ref_y[g*16+:16]={lower[g/8][(g%8)*8+:8],upper[g/8][(g%8)*8+:8]};
 end
 assign ref_uv={word,u};
 assign load=busy&&phase42==6;
 assign write_mv=load&&row==0;
 assign cell_write=held_first+9'(slot);
 assign new_mv=held_mv;
 wire [4:0] wx=held_x+5'(slot);
 wire [4:0] sb=5'(held_y[4:2])*5'd5+5'(wx[4:2]);
 wire [11:0] wa={sb,held_y[1],wx[1],held_y[0],wx[0],row};
 assign ref_addr={1'b0,dump?read_addr:wa};
 assign done=state==RANK&&(rank_done||complete)&&!busy;
 wire [1:0] dx=picked[1:0]-center[1:0]+2'd1;
 wire [1:0] dy=picked[8:7]-center[8:7]+2'd1;
 // Exact division by 20 in the range [0,299].
 wire [16:0] scaled=17'(first)*17'd205;
 wire [4:0] y=scaled[16:12];
 always_ff @(posedge clk)begin
    if(out_valid)position<=position+1'b1;
    if(reset||start)begin complete<=0;busy<=0;end
    else begin
       if(rank_done)complete<=1;
       if(state==WAIT_PICK&&selected&&picked!=center)begin
          held_first<=origin;held_x<=bx;held_y<=by;held_length<=length;held_mv<=picked;
          choice<=4'(dy)*4'd3+4'(dx);
          phase42<=0;row<=0;slot<=0;busy<=1;
       end else if(busy)begin
          phase42<=phase42+1'b1;
          case(phase42)
             1:upper[0]<=word;
             2:upper[1]<=word;
             3:lower[0]<=word;
             4:lower[1]<=word;
             5:u<=word;
             6:begin
                phase42<=0;row<=row+1'b1;
                if(row==7)begin
                   slot<=slot+1'b1;
                   if(4'(slot)+1'b1==held_length)busy<=0;
                end
             end
             default:;
          endcase
       end
    end
    if(reset)state<=IDLE;
    else case(state)
       IDLE:if(start)begin
          rank_cell<=0;pos<=0;rank_x<=0;state<=RANK;
       end
       RANK:begin
          if(valid)begin
             pos<=pos+1'b1;
             if(&pos)begin
                rank_cell<=rank_cell+1'b1;rank_x<=rank_x==19?0:rank_x+1'b1;
             end
          end
          if(offer)begin
             origin<=first;length<=run_length;by<=y;bx<=5'(first-9'(y)*9'd20);state<=BASE;
          end
          if(done)state<=IDLE;
       end
       BASE:begin
          center<=entry;has_south<=bx==0;has_east<=bx+5'(length)!=20;state<=WEST;
       end
       WEST:begin previous<=origin==0?0:entry;state<=EAST;end
       EAST:begin east<=entry;state<=SOUTH;end
       SOUTH:begin south<=entry;state<=ISSUE;end
       ISSUE:begin position<=0;block_count<=0;state<=SAMPLES;end
       SAMPLES:if(ready&&side==2)begin
          block_count<=block_count+1'b1;
          if(block_count+1'b1==length)state<=GO;
       end
       GO:state<=WAIT_PICK;
       WAIT_PICK:if(selected)begin
          if(picked==center)state<=POP;
          else begin block_count<=0;state<=LABEL;end
       end
       LABEL:begin
          block_count<=block_count+1'b1;
          if(block_count+1'b1==length)state<=POP;
       end
       POP:state<=RANK;
       default:state<=IDLE;
    endcase
 end
`ifndef SYNTHESIS
 always_ff @(posedge clk)if(!reset)begin
    if(selected)begin
      assert(!busy);
      assert(dx<3&&dy<3&&position==12'(length)*12'd384);
      $fdisplay(32'h80000002,"winner42 %0d %0d %0d %0d",origin,length,center,picked);
    end
    if(load)assert(cell_write<300&&choice<9);
    if(state==RANK&&valid)assert(rank_cell<300);
    if(req_valid)assert(req_ready);
    if(dump)assert(!load);
 end
`endif
endmodule
