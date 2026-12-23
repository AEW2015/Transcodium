`timescale 1ns/1ps
// Sol motion cost, with zero-code compatibility.
// Source arrives in sixteen rows. Candidate columns use the LAST byte layout.
// The stream supplies all 176 columns in order, even if a candidate is masked.
// Index order: centre, left, right, up, down, up-left, up-right, down-left,
// down-right, left by 32, right by 32. Candidate 0 is always valid.
module aligned_sad (
    input logic clk,reset,
    input logic start_valid,
    output logic start_ready,
    input logic [10:0] legal,
    input logic [4:0] visible_cols, visible_rows,
    input logic [7:0] min_gain_per_sample,
    input logic [3:0] cost_code, rate_hint,
    input logic [5:0] x, y, cols,
    input logic src_valid,
    output logic src_ready,
    input logic [127:0] src_row,
    input logic ref_valid,
    output logic ref_ready,
    input logic [127:0] ref_column,
    output logic [3:0] candidate, column,
    output logic result_valid,
    input logic result_ready,
    output logic [15:0] baseline_sad,best_sad,selected_sad,
    output logic [3:0] selected
);
    typedef enum logic [2:0] {IDLE,LOAD,SCAN,DRAIN,DECIDE,HOLD} state_t;
    state_t state;
    logic [10:0] mask;
    logic [4:0] width, height;
    logic [15:0] threshold;
    logic [3:0] row;
    logic [127:0] source [0:15];
    logic [5:0] valid;
    logic [7:0] tag [0:5];
    logic [127:0] a,b;
    logic include_col;
    logic [7:0] delta [0:15];
    logic [8:0] pairs [0:7];
    logic [9:0] quartets [0:3];
    logic [10:0] halves [0:1];
    logic [11:0] column_sad;
    logic [15:0] running;
    logic [3:0] winner;
    wire [3:0] ret_id = tag[5][7:4];
    wire [3:0] ret_col = tag[5][3:0];
    wire [15:0] subtotal = (ret_col==0 ? 16'd0 : running) + {4'b0,column_sad};
    // Prediction completes in the first 10 of at least 16 source-row clocks.
    wire [3:0] pred;
    wire near_new, have_two;
    sol_spatial shadow(.clk,.reset,.start(start_valid && start_ready),
        .commit(result_valid && result_ready),.x,.y,.cols,.choice(selected),
        .pred,.near_new,.have_two);
    // Gray-coded horizontal positions from -2 to +2: 5,1,0,2,6.
    // Two or more set bits in their XOR means at least 32 pixels.
    function automatic [2:0] col_of(input [3:0] id);
        case(id)
          1,5,7: col_of=1;
          2,6,8: col_of=2;
          9: col_of=5;
          10: col_of=6;
          default: col_of=0;
        endcase
    endfunction
    function automatic [1:0] row_of(input [3:0] id);
        case(id)
          3,5,6: row_of=1;
          4,7,8: row_of=2;
          default: row_of=0;
        endcase
    endfunction

    // Lambda in SAD per estimated bit. Snapshot pressure at block start.
    // Normalized to GLOBALMV: NEAREST +1, NEW +6 (+3 for the second axis,
    // +3 per axis >=32 pixels, +2 for class 5, +1 without recent
    // NEW, +1 for DRL). Original 9x9 pair prices are unchanged.
    logic [3:0] code_q, pressure_q;
    logic [9:0] lambda;
    logic zero_q, same_q, both_q;
    logic [1:0] big_q;
    logic far_q;
    wire [2:0] dc=col_of(candidate)^col_of(pred);
    wire [1:0] dr=row_of(candidate)^row_of(pred);
    logic [4:0] bits_q;
    logic [13:0] price2,price3,price4,price5;
    always_ff @(posedge clk) begin
        if(start_valid && start_ready) begin code_q<=cost_code; pressure_q<=rate_hint; end
        lambda<=10'(code_q)*(10'd16+{5'd0,pressure_q,1'b0});
        // Pipeline alongside tag[0..5]. Invalid data in bubbles is ignored.
        zero_q<=candidate==0; same_q<=candidate==pred;
        both_q<=dc!=0 && dr!=0;
        big_q<={1'b0,(dc==3 || dc>=5)}+{1'b0,dr==3};
        // XOR 7 denotes opposing one- and two-step vectors. Opposing
        // two-step vectors have XOR 3, and are exactly the pair 9/10.
        far_q<=dc==7 || (candidate>=9 && pred>=9 && candidate!=pred);
        bits_q<=zero_q ? 5'd0 : same_q ? 5'd1 :
                 (both_q ? 5'd9 : 5'd6) + (big_q==2 ? 5'd6 : big_q==1 ? 5'd3 : 5'd0)
                 + {4'd0,!near_new} + {4'd0,have_two} + {3'd0,far_q,1'b0};
        price2<=14'(lambda)*14'(bits_q);
        price3<=price2; price4<=price3; price5<=price4;
    end
    // Raw maximum 65280, price <= 690*19. 17 bits suffice for J.
    logic [16:0] running_cost,best_cost;
    logic [15:0] winner_sad;
    wire [16:0] subtotal_cost=(ret_col==0 ? {3'd0,price5} : running_cost)+{5'd0,column_sad};
    // Compute the gain gate several cycles before DECIDE, outside the
    // minimum comparison. Zero is first, strict ties preserve scan order.
    logic [16:0] gain_limit;
    always_ff @(posedge clk) gain_limit<={1'b0,baseline_sad}-{1'b0,threshold};
    wire meets_gain=!gain_limit[16] && best_cost<=gain_limit;

    assign start_ready = !reset && state == IDLE;
    assign src_ready = !reset && state == LOAD;
    assign ref_ready = !reset && state == SCAN;
    assign result_valid = !reset && state == HOLD;

    // The transpose is local to one source patch. A synchronous RAM adapter
    // should issue the next columns ahead of the input handshake.
    always_ff @(posedge clk) begin
        if (src_valid && src_ready)
            for (int x=0;x<16;x++) source[x][8*row+:8] <= src_row[8*x+:8];
        if (ref_ready && ref_valid) begin
            a <= source[column]; b <= ref_column;
            include_col <= {1'b0,column} < width;
        end
        tag[0] <= {candidate,column};
        for (int n=1;n<6;n++) tag[n] <= tag[n-1];
        for (int k=0;k<16;k++)
            delta[k] <= (!include_col || k >= height) ? 0 :
                (a[8*k+:8] >= b[8*k+:8] ? a[8*k+:8]-b[8*k+:8] : b[8*k+:8]-a[8*k+:8]);
        for (int k=0;k<8;k++) pairs[k] <= 9'(delta[2*k])+9'(delta[2*k+1]);
        for (int k=0;k<4;k++) quartets[k] <= 10'(pairs[2*k])+10'(pairs[2*k+1]);
        for (int k=0;k<2;k++) halves[k] <= 11'(quartets[2*k])+11'(quartets[2*k+1]);
        column_sad <= 12'(halves[0])+12'(halves[1]);
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            valid <= 0;
        end else begin
            valid <= {valid[4:0],ref_ready && ref_valid};
            case (state)
                IDLE: if (start_valid) begin
                    mask <= legal | 11'd1;
                    width <= visible_cols; height <= visible_rows;
                    threshold <= (16'(visible_cols) * 16'(min_gain_per_sample))
                        << (visible_rows == 8 ? 3 : 4);
                    row <= 0; column <= 0; candidate <= 0;
                    state <= LOAD;
`ifdef VERILATOR
                    if (visible_cols==0 || visible_cols>16) $fatal(1,"invalid width");
`endif
                end
                LOAD: if (src_valid) begin
                    row <= row+1'b1;
                    if (&row) state <= SCAN;
                end
                SCAN: if (ref_valid) begin
                    column <= column+1'b1;
                    if (&column) begin
                        if (candidate==10) state <= DRAIN;
                        else candidate <= candidate + 1'b1;
                    end
                end
                DECIDE: begin
                    selected <= meets_gain ? winner : 0;
                    selected_sad <= meets_gain ? winner_sad : baseline_sad;
                    state <= HOLD;
                end
                HOLD: if (result_ready) state <= IDLE;
                default: ;
            endcase
            if (valid[5]) begin
                running <= subtotal; running_cost <= subtotal_cost;
                if (&ret_col) begin
                    if (ret_id==0) baseline_sad <= subtotal;
                    if (ret_id==0 || (mask[ret_id] && subtotal<best_sad)) best_sad <= subtotal;
                    if (ret_id==0 || (mask[ret_id] && subtotal_cost<best_cost)) begin
                        winner <= ret_id; best_cost <= subtotal_cost; winner_sad <= subtotal;
                    end
                    if (ret_id==10) state <= DECIDE;
                end
            end
        end
    end
endmodule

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
