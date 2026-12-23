`timescale 1ns/1ps
// One LAST, no temporal candidates, fixed 16x16 raster in 64x64 Morton units.
// AV1 7.10.2 reduces to six distinct spatial locations. Close weights divided
// by four are 4,4,1. Outer weights are 1,2,2. Sort only the close set to get
// stack entry zero. Only count >1 and the second weight class are needed for DRL.
module fpv_mv_syntax (
    input logic clk, reset, start,
    input logic [5:0] x,y,cols,
    input logic [3:0] choice,
    output logic valid,last,
    input logic ready,
    output logic [9:0] addr,
    output logic [3:0] sym,top
);
    typedef enum logic [4:0] {IDLE, READ, ACC, SORT, CHOOSE, PREP, DELTA, WRITE_MV,
        NEW, GLOBAL, NEAREST, DRL, JOINT, SIGN, CLASS, OFFSET, FRAC} state_t;
    state_t state;
    // 8 rows avoid aliases including data kept from the preceding superblock.
    (* ram_style="block", syn_ramstyle="block_ram" *) logic [4:0] field [0:511];
    logic [5:0] bx,by;
    logic [3:0] mv;
    logic [5:0] mask;
    logic [2:0] issue;
    logic [8:0] raddr;
    logic [4:0] value;
    logic [4:0] n [0:5];
    logic [4:0] weight [0:2];
    logic [3:0] pred;
    logic have_two, close_two, near_new, is_new;
    logic signed [5:0] dv,dh;
    logic [2:0] count;
    logic axis;
    logic [9:0] context_addr;
    wire [2:0] r=by[2:0];
    always_comb begin
        case(issue)
          0: raddr = {r-3'd1,bx};
          1: raddr = {r,bx-6'd1};
          2: raddr = {r-3'd1,bx+6'd1};
          3: raddr = {r-3'd1,bx-6'd1};
          4: raddr = {r-3'd2,bx};
          default: raddr = {r,bx-6'd2};
        endcase
    end
    always_ff @(posedge clk) begin
        if (state==READ) value<=field[raddr];
        if (state==WRITE_MV) field[{r,bx}]<={is_new,mv};
    end
    // Horizontal locations in four-luma-pixel units.
    function automatic logic signed [5:0] col_of(input [3:0] id);
        case(id)
          1,5,7: col_of=-6'sd4;
          2,6,8: col_of= 6'sd4;
          9:  col_of=-6'sd8;
          10: col_of= 6'sd8;
          11: col_of=-6'sd1;
          12: col_of= 6'sd1;
          13: col_of=-6'sd2;
          14: col_of= 6'sd2;
          default: col_of=0;
        endcase
    endfunction
    function automatic logic signed [5:0] row_of(input [3:0] id);
        case(id)
          3,5,6: row_of=-6'sd4;
          4,7,8: row_of= 6'sd4;
          default: row_of=0;
        endcase
    endfunction
    wire [3:0] first = mask[0] ? n[0][3:0] : n[1][3:0];
    wire [5:0] other;
    for(genvar k=0;k<6;k++) assign other[k]=mask[k] && n[k][3:0]!=first;
    wire [1:0] neighbors={1'b0,mask[0]}+{1'b0,mask[1]};
    wire signed [5:0] diff=axis ? dh : dv;
    wire both=dh!=0 && dv!=0;
    wire [4:0] mag=diff[5] ? 5'(-diff) : 5'(diff);
    wire [3:0] mv_class=mag<=1 ? 1 : mag==2 ? 2 : mag<=4 ? 3 : mag<=8 ? 4 : 5;
    wire [4:0] offset_bits={mag[2:0],2'b00}-5'd1;
    wire [9:0] base=axis ? 10'd568 : 10'd560;
    always_comb begin
        valid=1; addr=0; sym=0; top=1; last=0;
        case(state)
          NEW: begin addr=context_addr; sym={3'b0,!is_new}; end
          GLOBAL: begin addr=541; sym={3'b0,mv!=0}; last=mv==0; end
          NEAREST: begin addr=neighbors==2 ? 553 : 552; last=1; end
          DRL: addr=close_two ? 554 : 555;
          JOINT: begin addr=556; top=3; sym={2'b0,dv!=0,dh!=0}; end
          SIGN: begin addr=base; sym={3'b0,diff[5]}; end
          CLASS: begin addr=base+1; top=10; sym=mv_class; end
          // Horizontal differences above 32 use MV_CLASS_5.
          // Transmit the low mv_class bits of (4*mag - 1), LSB first.
          OFFSET: begin
              addr=count==4 ? 10'd575 : base+2+10'(count);
              sym={3'b0,offset_bits[count]};
          end
          FRAC: begin addr=base+6; sym=3; top=3; last=axis || !both; end
          default: valid=0;
        endcase
    end
    always_ff @(posedge clk) begin
        if (reset) state<=IDLE;
        else case (state)
          IDLE: if (start) begin
              bx<=x; by<=y; mv<=choice; issue<=0;
              mask[0]<=y!=0;
              mask[1]<=x!=0;
              mask[2]<=y!=0 && x+6'd1<cols && !(x[0]&&y[0]) && !((&x[1:0])&&y[1]);
              mask[3]<=x!=0 && y!=0;
              mask[4]<=y>=2;
              mask[5]<=x>=2;
              state<=READ;
          end
          READ: begin
              if(issue!=0) n[issue-1'b1]<=value;
              if(issue==6) state<=ACC;
              else issue<=issue+1'b1;
          end
          ACC: begin
              for(int k=0;k<3;k++) begin
                  weight[k]<=!mask[k] ? 0 :
                       (mask[0] && n[0][3:0]==n[k][3:0] ? 5'd4 : 5'd0) +
                       (mask[1] && n[1][3:0]==n[k][3:0] ? 5'd4 : 5'd0) +
                       (mask[2] && n[2][3:0]==n[k][3:0] ? 5'd1 : 5'd0) +
                       (mask[3] && n[3][3:0]==n[k][3:0] ? 5'd1 : 5'd0) +
                       (mask[4] && n[4][3:0]==n[k][3:0] ? 5'd2 : 5'd0) +
                       (mask[5] && n[5][3:0]==n[k][3:0] ? 5'd2 : 5'd0);
              end
              have_two<=|other; close_two<=|other[2:0];
              near_new<=(mask[0] && n[0][4]) || (mask[1] && n[1][4]) || (mask[2] && n[2][4]);
              state<=SORT;
          end
          SORT: begin
              if (neighbors==0) pred<=0;
              else if (weight[2]>weight[0] && weight[2]>weight[1]) pred<=n[2][3:0];
              else if (weight[1]>weight[0]) pred<=n[1][3:0];
              else pred<=n[0][3:0];
              state<=CHOOSE;
          end
          CHOOSE: begin
              is_new<=mv!=0 && mv!=pred;
              case(neighbors)
                0: context_addr<=538;
                1: context_addr<=near_new ? 550 : 539;
                default: context_addr<=near_new ? 551 : 540;
              endcase
              state<=PREP;
          end
          PREP: begin
              dv<=row_of(mv)-row_of(pred);
              dh<=col_of(mv)-col_of(pred);
              state<=DELTA;
          end
          DELTA: begin axis<=dv==0; state<=WRITE_MV; end
          WRITE_MV: state<=NEW;
          default: if(valid && ready) begin
              if(last) state<=IDLE;
              else case(state)
                NEW: state<=is_new ? (have_two ? DRL : JOINT) : GLOBAL;
                GLOBAL: state<=NEAREST;
                DRL: state<=JOINT;
                JOINT: state<=SIGN;
                SIGN: state<=CLASS;
                CLASS: begin count<=0; state<=OFFSET; end
                OFFSET: begin
                    if (4'(count)+4'd1==mv_class) state<=FRAC;
                    count<=count+1'b1;
                end
                FRAC: begin axis<=1; state<=SIGN; end
                default: state<=IDLE;
              endcase
          end
        endcase
    end
`ifdef VERILATOR
    always_ff @(posedge clk) if (!reset) begin
        if (start && state!=IDLE) $fatal(1,"overlapping motion requests");
        if (start && (choice>14 || x>=cols || cols>60)) $fatal(1,"invalid motion position");
        if (state==JOINT && dh==0 && dv==0) $fatal(1,"zero differential NEWMV");
        if ($test$plusargs("mvlog") && state==WRITE_MV)
          $display("MV %d %d choice %d pred %d new %d drl %d ctx %d",bx,by,mv,pred,is_new,have_two,context_addr);
    end
`endif
endmodule
