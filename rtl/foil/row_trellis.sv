`timescale 1ns/1ps
// Accept up to 32 motion candidates per column for up to 20 columns.
// Costs exclude the horizontal transition. lambda and seed held for full row.
// Candidate components in half-luma units, abs(dx)+abs(dy) <= 63. The first option in every list is zero.
// A one-cycle row_reset starts a fresh row. Traceback order is right to left.
module row_trellis(
    input wire [13:0] target34,input wire [3:0] power34,
    input logic clk,row_reset,
    input logic prep,
    input logic [3:0] prep_index,
    input logic [13:0] seed,
    input logic [19:0] lambda,
    input logic valid,last_column,last_candidate,
    input logic [13:0] motion,
    input logic [31:0] cost,
    input logic [13:0] default_mv,north_mv,
    input logic has_north,
    output logic ready,
    output logic result,last,
    output logic [13:0] picked,
    output logic [4:0] bits,
    input logic accept
);
    // The all-zero option guarantees a finite path. At 12 attempts
    // lambda is at most 19381. Every legal path costs at most
    // 20*(2^25-1+22*19381) < 2^30. Bit 30 marks infinity.
    // Packed paths are {31-bit accumulated score, 5-bit index, 5-bit rate}.
    // Entries are {score,motion}. Traceback uses {index,rate,motion}.
    typedef enum logic [2:0] {LOAD,EVAL,DRAIN,FINAL,READ,EMIT,FINISH} state_t;
    state_t state;
    logic [44:0] table_mv[0:7][0:7];
    (* syn_ramstyle="block_ram" *) logic [23:0] memory[0:1023],record_q;
    logic [4:0] col,option_ix,prev_last,trace_ix;
    logic [1:0] group_ix;
    logic [13:0] query;
    // Capture the unpriced dictionary word and neighbor in LOAD.
    // Compute both rate flags in EVAL; only the following stage adds.
    (* syn_preserve=1 *) logic [24:0] distortion;
    logic [13:0] north_q;
    logic above_valid;
    logic [1:0] surcharge;
    logic [15:0] triple;
    wire [15:0] once={1'b0,lambda[14:0]};
    wire [15:0] fee=surcharge==3?triple:surcharge==2?(once<<1):surcharge==1?once:16'b0;
    always_ff @(posedge clk)begin
        triple<=once+(once<<1);
        surcharge<={above_valid&&(query!=north_q),query!=default_mv};
    end
    logic end_block,end_row;
    logic [40:0] prior,final_best;
    function automatic logic [6:0] absdiff(input logic signed [6:0] a,b);
        absdiff = a>b ? a-b : b-a;
    endfunction
    function automatic logic [4:0] price(input logic zero,input logic [6:0] dx,dy);
        logic [6:0] distance_mv;
        logic [2:0] mag;
        begin
            distance_mv=dx+dy;
            mag=distance_mv[5]?5:distance_mv[4]?4:distance_mv[3]?3:distance_mv[2]?2:distance_mv[1]?1:0;
            price=distance_mv==0 ? 0 : zero ? 4 : distance_mv[6] ? 31 : 5'd8+{1'b0,mag,(|dx)&&(|dy)};
        end
    endfunction
    function automatic logic [40:0] smaller(input logic [40:0] a,b);
        smaller=a[40:10]<=b[40:10] ? a:b;
    endfunction
    // Reject overflowing dimensions at the last representable transaction.
    // The producer must also enforce the limits before issuing a row in hardware.
`ifndef SYNTHESIS
    function automatic logic legal_mv(input logic [13:0] mv);
        legal_mv=8'(absdiff(mv[6:0],0))+8'(absdiff(mv[13:7],0))<=8'd63;
    endfunction
    wire [4:0] input_ix=state==DRAIN?5'b0:state==EVAL?option_ix+1'b1:option_ix;
    wire [4:0] input_col=state==DRAIN?col+1'b1:col;
    always_ff @(posedge clk) if(!row_reset && valid && ready)begin
        assert(input_ix!=31 || last_candidate) else $fatal(1,"too many candidates");
        assert(lambda<=19381 && cost<=33554431);
        assert(input_col!=19 || !last_candidate || last_column) else $fatal(1,"too many columns");
        assert(input_ix!=0 || motion==0) else $fatal(1,"missing zero");
        assert(legal_mv(seed)) else $fatal(1,"invalid seed");
        assert(legal_mv(motion)) else $fatal(1,"invalid motion");
    end
`endif
    // Preprice once per trial, in parallel for the eight lanes.
    // Reachable rates 8..19 use their low nibble. 4 has its own slot.
    // Zero would alias 16, so assign it to the otherwise unused slot 5.
    logic [18:0] running;
    wire [18:0] base_cost={4'd0,lambda[14:0]};
    wire [18:0] value=prep_index==0 ? base_cost<<4 :
                      prep_index==4 ? base_cost<<2 :
                      prep_index==5 ? 19'd0 :
                      prep_index==8 ? base_cost<<3 : running+base_cost;
    always_ff @(posedge clk)if(prep)running<=value;
    (* syn_ramstyle="distributed",ram_style="distributed" *) logic [18:0] pay[0:15];
    always_ff @(posedge clk)if(prep)pay[prep_index]<=value;

    assign result=state==EMIT;
    assign picked=record_q[13:0];
    assign bits=record_q[18:14];
    assign last=col==0;
    // A new eight-predecessor group issues on every EVAL edge.
    // No candidate in this column can reference the column being
    // written. Only its last candidate must wait for the drain.
    logic [7:0] live,tail,close_group;
    logic [1:0] group_pipe[0:7];
    logic [4:0] id_pipe[0:7];
    logic [13:0] mv_pipe[0:7];
    logic [25:0] dist_pipe[0:7];
    // Use six of the original eight data stages, with no throughput change.
    reg [13:0] hint34;
    reg [7:0] dx0,dy0,ax1,ay1,gap2;
    reg [1:0] strength[0:2];
    reg [4:0] units3;
    reg [25:0] charge4;
    reg [15:0] fees[1:5];
    wire [3:0] capped34=gap2>=8?4'd8:gap2[3:0];
    always_ff @(posedge clk)begin
        if(valid&&ready)hint34<=target34;
        dx0<={query[6],query[6:0]}-{hint34[5],hint34[5:0],1'b0};
        dy0<={query[13],query[13:7]}-{hint34[11],hint34[11:6],1'b0};
        strength[0]<=hint34[13:12];
        ax1<=dx0[7]?-dx0:dx0;ay1<=dy0[7]?-dy0:dy0;
        strength[1]<=strength[0];
        gap2<=ax1+ay1;strength[2]<=strength[1];
        units3<=strength[2][1]?{capped34,1'b0}:strength[2][0]?{1'b0,capped34}:5'b0;
        charge4<=!power34[3]?26'b0:power34[1]?{10'd0,units3,11'd0}:{12'd0,units3,9'd0};
        fees[1]<=fee;
        for(int i=2;i<=5;i++)fees[i]<=fees[i-1];
    end

    wire last_group=group_ix==prev_last[4:3];
    always_ff @(posedge clk)begin
        live<=row_reset?8'b0:{live[6:0],state==EVAL};
        tail<={tail[6:0],end_block};
        close_group<={close_group[6:0],last_group};
        group_pipe[0]<=group_ix;id_pipe[0]<=option_ix;
        mv_pipe[0]<=query;dist_pipe[0]<={1'b0,distortion};
        dist_pipe[1]<=dist_pipe[0];
        dist_pipe[5]<=dist_pipe[4]+charge4;
        dist_pipe[6]<={1'b0,dist_pipe[5][25]?25'h1ffffff:dist_pipe[5][24:0]}+{10'b0,fees[5]};
        for(int i=1;i<8;i++)begin
            group_pipe[i]<=group_pipe[i-1];id_pipe[i]<=id_pipe[i-1];
            mv_pipe[i]<=mv_pipe[i-1];if(i>=2&&i!=5&&i!=6)dist_pipe[i]<=dist_pipe[i-1];
        end
    end
    wire [40:0] lane_path[0:7];
    for(genvar lane=0;lane<8;lane++)begin: lanes
        logic [44:0] pred;
        logic [30:0] score1,score2;
        logic valid0,valid1,valid2;
        logic [6:0] dx,dy;
        logic [4:0] rate;
        logic [40:0] path;
        always_ff @(posedge clk)begin
            // A. Read the preceding column, or the row seed.
            pred<=col==0 ? {31'd0,seed} : table_mv[lane][{!col[0],group_ix}];
            valid0<={group_ix,3'(lane)}<=prev_last;
            // B. Exact distances with unsigned 7-bit results.
            dx<=absdiff(mv_pipe[0][6:0],pred[6:0]);
            dy<=absdiff(mv_pipe[0][13:7],pred[13:7]);
            score1<=pred[44:14];valid1<=valid0&&!pred[44];
            // C. The zero override follows the distance-zero test.
            rate<=price(mv_pipe[1]==0,dx,dy);
            score2<=score1;valid2<=valid1;
            // D. Score this transition using the trial's precomputed rates.
            path[40:10]<=!valid2||rate==31?'1:score2+31'(pay[rate==0?4'd5:rate[3:0]]);
            path[9:0]<={group_pipe[2],3'(lane),rate};
        end
        assign lane_path[lane]=path;
    end
    logic [40:0] pairs[0:3],quads[0:1],octet;
    always_ff @(posedge clk)begin
        // E through G. Keep the left entry on ties at every level.
        for(int i=0;i<4;i++)pairs[i]<=smaller(lane_path[2*i],lane_path[2*i+1]);
        for(int i=0;i<2;i++)quads[i]<=smaller(pairs[2*i],pairs[2*i+1]);
        octet<=smaller(quads[0],quads[1]);
        // H. An adjacent group of the same option consumes the prior
        // result directly. Idle cycles never overwrite it.
        if(live[6])prior<=group_pipe[6]==0?octet:smaller(prior,octet);
    end
    wire emit_cost=live[7]&&close_group[7];
    wire [30:0] score=prior[40]?'1:prior[40:10]+31'(dist_pipe[7]);
    wire [4:0] index=id_pipe[7];
    logic [40:0] option_q;
    logic compare_q;
    wire [40:0] best=(option_q[9:5]==0)?option_q:smaller(final_best,option_q);
    always_ff @(posedge clk)begin
        // I. Commit one option, preserving the exact traceback payload.
        compare_q<=emit_cost&&!row_reset;
        if(emit_cost&&!row_reset)begin
            table_mv[index[2:0]][{col[0],index[4:3]}]<={score,mv_pipe[7]};
            memory[{col,index}]<={prior[9:0],mv_pipe[7]};
            option_q<={score,index,5'd0};
        end
        // J. Only the last column requires this minimum for traceback.
        if(compare_q)final_best<=best;
    end
    // Register ready to keep the synchronous dictionary address independent
    // of the predecessor datapath. In EVAL, capture the next option on the
    // final launch. DRAIN overlaps the next column's first option with the
    // last write, leaving its table read safely one clock later.
    wire take=valid&&ready;
    wire next_short=state==DRAIN ? index<8 : prev_last<8;
    always_ff @(posedge clk)begin
        if(row_reset)begin
            col<=0;option_ix<=0;prev_last<=0;state<=LOAD;ready<=1;
        end else begin
          if(take)begin
            query<=motion;distortion<=cost[24:0];end_block<=last_candidate;end_row<=last_column;
            north_q<=north_mv;above_valid<=has_north;
            group_ix<=0;ready<=next_short&&!last_candidate;
          end
          case(state)
          LOAD: if(take)state<=EVAL;
          EVAL: if(last_group)begin
            if(end_block)begin state<=DRAIN;ready<=0;end
            else begin option_ix<=option_ix+1'b1;state<=take?EVAL:LOAD;end
          end else begin
            group_ix<=group_ix+1'b1;
            ready<=!end_block&&group_ix+1'b1==prev_last[4:3];
          end
          DRAIN: if(emit_cost&&tail[7])begin
            option_ix<=0;
            prev_last<=index;
            if(end_row)state<=FINAL;
            else begin col<=col+1'b1;state<=take?EVAL:LOAD;end
          end else ready<=live[6]&&close_group[6]&&tail[6]&&!end_row;
          FINAL: begin trace_ix<=best[9:5];state<=READ;end
          READ: begin record_q<=memory[{col,trace_ix}];state<=EMIT;end
          EMIT: if(accept)begin
            trace_ix<=record_q[23:19];
            col<=col-1'b1;
            state<=last ? FINISH:READ;
          end
          default: state<=FINISH;
        endcase
        end
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!row_reset)begin
        assert(ready==(state==LOAD||(state==EVAL&&last_group&&!end_block)||
                      (state==DRAIN&&emit_cost&&tail[7]&&!end_row)));
        if(emit_cost&&tail[7])assert(state==DRAIN&&index==option_ix);
        if(state==FINAL)assert(compare_q&&live==0);
        if(emit_cost&&!prior[40])assert(!score[30]);
    end
`endif
endmodule
