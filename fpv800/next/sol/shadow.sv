// Same field, address, mask, tie and weights as fpv_mv_syntax, written on
// committed SEARCH result. Including the two blocks pending in the token queue
// avoids waiting for entropy. Mask prevents reads of stale data on frame reset.
// Table is one additional 512x5 synchronous 1R1W store. No additional LAST reads.
module sol_spatial (
    input logic clk, reset, start, commit,
    input logic [5:0] x,y,cols,
    input logic [3:0] choice,
    output logic [3:0] pred,
    output logic near_new, have_two
);
    typedef enum logic [2:0] {IDLE, READ, MATCH, ACC, SORT, WAIT_CHOICE} state_t;
    state_t state;
    (* ram_style="block", syn_ramstyle="block_ram" *) logic [4:0] field [0:511];
    logic [5:0] bx,by,mask;
    logic [2:0] issue;
    logic [8:0] raddr;
    logic [4:0] value;
    logic [4:0] n [0:5];
    logic [5:0] eq [0:2];
    logic [3:0] weight [0:2];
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
        if (commit) field[{r,bx}]<={choice!=0 && choice!=pred,choice};
    end
    wire [3:0] first = mask[0] ? n[0][3:0] : n[1][3:0];
    wire [5:0] other;
    for(genvar k=0;k<6;k++) assign other[k]=mask[k] && n[k][3:0]!=first;
    always_ff @(posedge clk) begin
        if (reset) state<=IDLE;
        else case (state)
          IDLE: if (start) begin
              bx<=x; by<=y; issue<=0;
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
              if(issue==6) state<=MATCH;
              else issue<=issue+1'b1;
          end
          MATCH: begin
              for(int k=0;k<3;k++) for(int j=0;j<6;j++)
                  eq[k][j]<=mask[k] && mask[j] && n[k][3:0]==n[j][3:0];
              have_two<=|other;
              near_new<=(mask[0] && n[0][4]) || (mask[1] && n[1][4]) || (mask[2] && n[2][4]);
              state<=ACC;
          end
          ACC: begin
              for(int k=0;k<3;k++)
                  weight[k]<={1'b0,eq[k][0],eq[k][4],eq[k][2]}+
                             {1'b0,eq[k][1],eq[k][5],eq[k][3]};
              state<=SORT;
          end
          SORT: begin
              if (mask[1:0]==0) pred<=0;
              else if (weight[2]>weight[0] && weight[2]>weight[1]) pred<=n[2][3:0];
              else if (weight[1]>weight[0]) pred<=n[1][3:0];
              else pred<=n[0][3:0];
              state<=WAIT_CHOICE;
          end
          WAIT_CHOICE: if(commit) state<=IDLE;
          default: state<=IDLE;
        endcase
`ifdef VERILATOR
        if(!reset && ((start && state!=IDLE) || (commit && state!=WAIT_CHOICE)))
            $fatal(1,"bad spatial predictor schedule");
`endif
    end
endmodule
