`timescale 1ns/1ps
// Feed one complete field to the extended row trellis, retrying under
// the original 1152 or 1600 bit policy. Bank the most recent feasible
// result while bisecting. Completed fields remain readable in raster order.
module price13 #(parameter integer EARLY_REJECT=0)(
    input wire [13:0] target34,input wire [3:0] power34,
    input wire clk,reset,go,
    input wire [13:0] global_mv,
    input wire cap1600,
    output wire rd_en,
    output wire [8:0] rd_cell,
    output wire [4:0] rd_id,
    input wire [13:0] rd_motion,
    input wire [24:0] rd_cost,
    input wire [5:0] rd_size,
    output wire done,
    input wire [8:0] map_addr,
    output wire [13:0] map_mv,
    output logic [12:0] map_bits,
    output logic [3:0] passes,
    output wire pass_end,
    output wire [19:0] price,
    output logic [12:0] pass_bits,
    output wire trace_valid,
    output logic [8:0] index,
    output wire [13:0] trace_mv
);
    localparam [2:0] IDLE=0,INIT=1,FEED=2,TRACE=3,DECIDE=4,FINISHED=5,PREP=6;
    logic [3:0] prep_index;
    logic [2:0] state;
    logic [4:0] col,option_id;
    logic [3:0] row;
    logic [13:0] above[0:19],seed,global_q;
    logic large_cap,bank,saved_bank,uniform_map;
    // The greatest reachable price is 19381 at pass twelve.
    logic [14:0] floor_price,ceil_price,trial;
    assign price={5'd0,trial};
    logic [1:0] bisect;
    (* syn_ramstyle="block_ram" *) logic [13:0] field[0:1023],value_q;
    wire [4:0] bits;
    wire ready,last;
    wire end_col={1'b0,option_id}+1'b1==rd_size;
    wire push=state==FEED&&ready;
    wire next_cell=push&&end_col&&col!=19;
    assign rd_en=state==INIT||state==FEED;
    assign rd_cell=index+9'(next_cell);
    assign rd_id=push?(end_col?5'b0:option_id+1'b1):option_id;
    assign done=state==FINISHED;
    assign pass_end=state==DECIDE;
    assign map_mv=uniform_map?global_q:value_q;
    wire [31:0] base={7'b0,rd_cost};
    row_trellis tr(.target34,.power34,
        .clk,.prep(state==PREP),.prep_index,.row_reset(reset||state==INIT),.seed,.lambda(price),
        .valid(state==FEED),.last_column(col==19),.last_candidate(end_col),
        .motion(rd_motion),.cost(base),.default_mv(global_q),.north_mv(above[col]),.has_north(row!=0),.ready,
        .result(trace_valid),.last,.picked(trace_mv),.bits,.accept(1'b1));
    // Cost, MV and option count arrive synchronously. The next request is
    // issued on the trellis accept edge, no per-candidate bubbles.
    always_ff @(posedge clk)begin
        if(state==TRACE&&trace_valid)begin
            field[{bank,index}]<=trace_mv;
            above[col]<=trace_mv;
        end
        value_q<=field[{saved_bank,map_addr}];
    end
    localparam [3:0] policy38=4'd1;
    reg [12:0] budget;
    always @(posedge clk)if(go)begin
        budget<=cap1600 ? 1600 : 1152;
        if(power34[2])case(policy38)
          1:if(cap1600)budget<=1280;
          2:if(cap1600)budget<=power34[0]?1440:1280;
          3:if(cap1600)budget<=power34[0]?1280:1152;
          4:budget<=cap1600?1280:960;
          5:budget<=cap1600?1280:1024;
          6:budget<=cap1600?(power34[0]?1440:1280):1024;
          7:budget<=cap1600?1280:896;
          8:budget<=cap1600?1152:960;
          9:if(cap1600)budget<=1440;
          default:;
        endcase
    end
    // Row traceback is final. Its price cannot be reduced by future rows.
    // A rejected trial may end here because retries reset to the zero seed
    // and overwrite from row zero. Preserve any previously feasible bank.
    wire [12:0] next_bits=pass_bits+{8'b0,bits};
    wire ok=pass_bits<=budget;
    wire near_cap=pass_bits>=budget-13'd50;
    // Reuse the 16-clock PREP interval to calculate both possible
    // following prices before the final bit count arrives. When no upper
    // bracket exists, averaging trial and 2*trial gives floor(1.5*trial).
    wire [15:0] target=prep_index[0]?(ceil_price==0?{trial,1'b0}:{1'b0,ceil_price}):{1'b0,floor_price};
    wire [15:0] sum={1'b0,trial}+target;
    logic [14:0] down,up;
    logic halt_fit,halt_over;
    always_ff @(posedge clk)if(state==PREP)begin
        if(prep_index[0])up<=sum[15:1];else down<=sum[15:1];
        halt_fit<=!large_cap||floor_price==0||bisect>=2||trial<=floor_price+1'b1;
        halt_over<=ceil_price!=0&&(bisect>=2||ceil_price<=trial+1'b1);
    end
    wire stop_search=passes==12||(ok?(near_cap||halt_fit):halt_over);
    always_ff @(posedge clk)begin
        if(reset)begin
            state<=IDLE;passes<=0;trial<=0;floor_price<=0;ceil_price<=0;
            saved_bank<=0;uniform_map<=1;global_q<=0;index<=0;
            map_bits<=0;bank<=0;pass_bits<=0;col<=0;option_id<=0;row<=0;
            seed<=0;bisect<=0;large_cap<=0;
        end else case(state)
            IDLE,FINISHED:if(go)begin
                trial<=225;floor_price<=0;ceil_price<=0;bisect<=0;
                seed<=0;bank<=0;passes<=1;map_bits<=0;pass_bits<=0;uniform_map<=1;
                global_q<=global_mv;large_cap<=cap1600;
                col<=0;row<=0;option_id<=0;index<=0;prep_index<=0;state<=PREP;
            end
            PREP:begin
                prep_index<=prep_index+1'b1;
                if(prep_index==15)state<=INIT;
            end
            INIT:state<=FEED;
            FEED:if(ready)begin
                option_id<=rd_id;
                if(end_col)begin
                    if(col==19)state<=TRACE;
                    else begin col<=col+1'b1;index<=index+1'b1;end
                end
            end
            TRACE:if(trace_valid)begin
                pass_bits<=next_bits;
                if(last)begin
                    if(row==15||(EARLY_REJECT!=0&&next_bits>budget))state<=DECIDE;
                    else begin
                        seed<=trace_mv;index<=index+9'd20;row<=row+1'b1;state<=INIT;
                    end
                end else begin col<=col-1'b1;index<=index-1'b1;end
            end
            DECIDE:begin
                if(ok)begin
                    uniform_map<=0;map_bits<=pass_bits;saved_bank<=bank;bank<=!bank;
                end
                if(stop_search)state<=FINISHED;
                else begin
                    if(ok)ceil_price<=trial;else floor_price<=trial;
                    if(ok||ceil_price!=0)bisect<=bisect+1'b1;
                    trial<=ok?down:up;
                    passes<=passes+1'b1;pass_bits<=0;row<=0;index<=0;seed<=0;
                    prep_index<=0;state<=PREP;
                end
            end
            default:state<=IDLE;
        endcase
    end
`ifndef SYNTHESIS
    wire [19:0] oracle_lo=ok?20'(floor_price):price;
    wire [19:0] oracle_hi=ok?price:20'(ceil_price);
    wire oracle_stop=(ok&&(!large_cap||floor_price==0||near_cap||bisect>=2))||passes==12||
                    (oracle_hi!=0&&(bisect>=2||oracle_hi<=oracle_lo+1'b1));
    wire [19:0] oracle_next=oracle_hi==0?price+(price>>1):(oracle_hi+oracle_lo)>>1;
    always_ff @(posedge clk)if(!reset)begin
        if(state==DECIDE)begin
            assert(price>0&&price<=19381);
            assert(stop_search==oracle_stop);
            assert(20'(ok?down:up)==oracle_next);
        end
        assert(!go||state==IDLE||state==FINISHED);
        if(state==FEED)assert(rd_size>0&&rd_size<=32&&{1'b0,option_id}<rd_size);
        if(trace_valid)assert(state==TRACE&&last==(col==0));
        assert(index<320&&col<20&&passes<=12);
    end
`endif
endmodule
