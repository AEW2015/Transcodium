    // Prediction completes in the first 10 of at least 16 source-row clocks.
    wire [3:0] pred;
    wire near_new, have_two;
    sol_spatial shadow(.clk,.reset,.start(start_valid && start_ready),
        .commit(result_valid && result_ready),.x,.y,.cols,.choice(selected),
        .pred,.near_new,.have_two);
    function automatic [1:0] col_of(input [3:0] id);
        case(id)
          1,5,7: col_of=1;
          2,6,8: col_of=2;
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
    // +3 per delta of 32 pixels, +1 without recent NEW, +1 for DRL).
    logic [3:0] code_q, pressure_q;
    logic [9:0] lambda;
    logic zero_q, same_q, both_q;
    logic [1:0] big_q;
    wire [1:0] dc=col_of(candidate)^col_of(pred);
    wire [1:0] dr=row_of(candidate)^row_of(pred);
    logic [4:0] bits_q;
    logic [13:0] price2,price3,price4,price5;
    always_ff @(posedge clk) begin
        if(start_valid && start_ready) begin code_q<=cost_code; pressure_q<=rate_hint; end
        lambda<=10'(code_q)*(10'd16+{5'd0,pressure_q,1'b0});
        // Pipeline alongside tag[0..5]. Invalid data in bubbles is ignored.
        zero_q<=candidate==0; same_q<=candidate==pred;
        both_q<=dc!=0 && dr!=0;
        big_q<={1'b0,dc==3}+{1'b0,dr==3};
        bits_q<=zero_q ? 5'd0 : same_q ? 5'd1 :
                 (both_q ? 5'd9 : 5'd6) + (big_q==2 ? 5'd6 : big_q==1 ? 5'd3 : 5'd0)
                 + {4'd0,!near_new} + {4'd0,have_two};
        price2<=14'(lambda)*14'(bits_q);
        price3<=price2; price4<=price3; price5<=price4;
    end
    // Raw maximum 65280, price <= 690*17. 17 bits suffice for J.
    logic [16:0] running_cost,best_cost;
    logic [15:0] winner_sad;
    wire [16:0] subtotal_cost=(ret_col==0 ? {3'd0,price5} : running_cost)+{5'd0,column_sad};
    // Compute the gain gate several cycles before DECIDE, outside the
    // minimum comparison. Zero is first, strict ties preserve scan order.
    logic [16:0] gain_limit;
    always_ff @(posedge clk) gain_limit<={1'b0,baseline_sad}-{1'b0,threshold};
    wire meets_gain=!gain_limit[16] && best_cost<=gain_limit;
