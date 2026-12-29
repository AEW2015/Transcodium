`timescale 1ns/1ps
// Original 320x240 pilot. Each motion word packs {dy[6:0],dx[6:0]} in
// signed half-pixel units. Start before the search, then feed 300 joined
// results in raster order. Their score slots are zero, W, E, N, S.
// Every unique option appears at offer_valid, including cached early ones.
// Accept until batch_end (a pulse, possibly on the final transfer). Only
// then return the non-cached costs, indexed by offer_id. Order is arbitrary.
// Once complete, the indexed dictionary stays readable until next start.
module split_lists13 #(parameter integer NO_GLOBAL=1)(
    input wire [13:0] target34,input wire active36,input wire [2:0] offer34,
    input wire wide,
    input wire [29:0] compact_dx,compact_dy,
    output wire fetch_data,save_a,save_b,
    output wire [8:0] idx_a,idx_b,
    output wire [137:0] input_a,
    output wire [124:0] input_b,
    input wire [137:0] output_a,
    input wire [124:0] output_b,
    input wire clk,reset,start,
    input wire [13:0] global_mv,
    input wire has_previous,
    input wire in_valid,
    output wire in_ready,
    input wire [34:0] dx,dy,
    input wire signed [5:0] int_dx,int_dy,
    input wire [124:0] scores,
    input wire [13:0] previous,
    output logic [8:0] cell_id,
    output logic [2:0] phase,
    output wire offer_valid,
    input wire offer_ready,
    output wire [4:0] offer_id,
    output wire [13:0] offer_mv,
    output wire cached,
    output logic [24:0] cached_cost,
    output wire batch_end,
    input wire result,
    output wire result_ready,
    input wire [4:0] tag,
    input wire [24:0] cost,
    output wire complete,
    input wire rd_en,
    input wire [8:0] rd_cell,
    input wire [4:0] rd_id,
    output wire [13:0] rd_motion,
    output wire [24:0] rd_cost,
    output wire [5:0] rd_size,
    output wire [13:0] mode0,mode1,
    output wire commit,
    output logic [5:0] size,
    output logic [13:0] winner,
    output logic [24:0] win_cost,
    output logic [4:0] win_id
);
    localparam [2:0] BASE=0,EXCHANGE=1,WIDE=2,REFINE=3,SPREAD=4;
    localparam [3:0] IDLE=0,INGEST=1,PRE=2,RELOAD=3,ENUMERATE=4,
                     SCORE=5,STORE=6,FINISH=7;
    logic [3:0] state;
    logic [4:0] column,pos;
    logic [13:0] global_q;
    logic prior;
    wire votes_ready;
    wire take=in_valid&&in_ready;
    assign in_ready=state==INGEST&&votes_ready;
    assign complete=state==FINISH;
    assign commit=state==STORE;
    votes13 histogram(.clk,.reset,.start,.valid(take),.dx(int_dx),.dy(int_dy),
                      .ready(votes_ready),.mode0,.mode1);

    // Store both sets of integer winners with the implied low
    // half-pixel bits removed. The exchange and wide phases never
    // consume the seeds and the proposals on different addresses.
    wire [137:0] read_q=output_a;
    wire [27:0] seed=read_q[27:0];
    wire [59:0] long_q=read_q[87:28],coarse_in;
    wire [49:0] short_q=read_q[137:88],short_in;
    wire [69:0] q;
    // Early costs retire on each BASE commit. Reuse those same bits
    // for the immutable initial and refined winners of that cell.
    wire [124:0] history_q=output_b;
    wire [124:0] early=history_q;
    wire [43:0] initial_q=history_q[43:0];
    wire [43:0] refined_q=history_q[87:44];
    wire visible=cell_id<300;
    wire [8:0] safe_id=visible?cell_id:9'd0;
    wire [13:0] own=seed[13:0],past=seed[27:14];
    wire [13:0] neighbor=initial_q[13:0];
    generate for(genvar i=0;i<5;i++)begin:pack
        assign coarse_in[i*12+:12]={dy[i*7+1+:6],dx[i*7+1+:6]};
        assign short_in[i*10+:10]={compact_dy[i*6+1+:5],compact_dx[i*6+1+:5]};
        assign q[i*14+:14]=wide?
            {long_q[i*12+6+:6],1'b0,long_q[i*12+:6],1'b0}:
            {short_q[i*10+9],short_q[i*10+5+:5],1'b0,
             short_q[i*10+4],short_q[i*10+:5],1'b0};
    end endgenerate
    // One synchronous read per array. Look ahead one position for neighbors.
    localparam [1:0] sweep36=2'd1;
    wire append36=active36&&sweep36!=0;
    localparam [1:0] bridge36=2'd2;
    logic [4:0] next_pos;
    logic [8:0] address;
    wire [4:0] look=state==ENUMERATE?next_pos:5'd0;
    always_comb begin
        next_pos=pos+1'b1;
        if(phase==BASE)begin
            if(NO_GLOBAL!=0&&pos==0)next_pos=2;
            if(pos==5&&global_q==0)next_pos=15;
            if(pos==9||pos==20)next_pos=pos+2; // centers already proposed
        end
        address=safe_id;
        if(phase==BASE)begin
            if(look==15&&column>0)address=safe_id-1'b1;
            if(look==26&&column<19)address=safe_id+1'b1;
        end else if(phase==EXCHANGE||phase==SPREAD)begin
            case(phase!=SPREAD?look:look[2:1]==3?{4'b0010,look[0]}:{3'b0,look[1:0]})
                0,6:if(column>0)address=safe_id-1'b1;
                1,7:if(column<19)address=safe_id+1'b1;
                2:if(safe_id>=20)address=safe_id-9'd20;
                3:if(safe_id<280)address=safe_id+9'd20;
                4:if(column>1)address=safe_id-9'd2;
                5:if(column<18)address=safe_id+9'd2;
                default:address=safe_id;
            endcase
        end
    end
    wire advance=state!=ENUMERATE||!offer_valid||offer_ready;
    // PRE reads the current cell's winner, RELOAD prefetches the first
    // neighbor. Each subsequent step advances the neighbor address once.
    assign fetch_data=advance&&state>=PRE&&state<=STORE;
    assign save_a=take;
    assign save_b=take||(commit&&((phase==BASE&&visible)||phase==REFINE));
    assign idx_a=(take||(commit&&phase==EXCHANGE))?safe_id:address;
    assign idx_b=(save_b||phase==BASE||state==PRE)?safe_id:address;
    assign input_a={short_in,coarse_in,previous,int_dy,1'b0,int_dx,1'b0};
    assign input_b=take?scores:phase==BASE?{81'd0,win_cost,win_id,winner}:
                                  {37'd0,win_cost,win_id,winner,initial_q};
`ifndef SYNTHESIS
    logic [8:0] last_addr;
    always_ff @(posedge clk)if(!reset)begin
        if(advance)last_addr<=(commit&&phase==EXCHANGE)?safe_id:address;
        if(state==ENUMERATE&&phase==WIDE)assert(last_addr==cell_id);
        if(commit&&phase==REFINE)assert(last_addr==cell_id);
        if(take)begin
            for(integer j=0;j<5;j++)begin
                assert(!dx[7*j]&&!dy[7*j]);
                assert(!compact_dx[6*j]&&!compact_dy[6*j]);
            end
        end
    end
`endif

    // Generate a coordinate in an extra signed bit so a boundary +/-1
    // is rejected before narrowing. In particular +64 must not wrap.
    logic [13:0] origin;
    logic signed [1:0] ox,oy;
    logic source_ok,last;
    wire [13:0] tracked34={target34[11:6],1'b0,target34[5:0],1'b0};
    wire viable34=|target34[13:12];
    // During PRE the table reads our own guide. Positions zero and one
    // read the western and eastern neighbor. Summing integer vectors
    // gives the average directly in half-pixel units, without division.
    logic [13:0] local36,average_l36,average_r36;
    logic accepted_l36,accepted_r36;
    wire [6:0] ax36={local36[5],local36[5:0]}+{target34[5],target34[5:0]};
    wire [6:0] ay36={local36[11],local36[11:6]}+{target34[11],target34[11:6]};
    wire pair36=viable34&&|local36[13:12];
    always @(posedge clk)if(phase==SPREAD)begin
        if(state==RELOAD&&line==0)local36<=target34;
        if(state==ENUMERATE&&pos==0)begin
            average_l36<={ay36,ax36};
            accepted_l36<=pair36&&column>0;
        end
        if(state==ENUMERATE&&pos==1)begin
            average_r36<={ay36,ax36};
            accepted_r36<=pair36&&column<19;
        end
    end
    wire priority34=viable34&&offer34==1;
    wire extra34=viable34&&offer34==2;
    wire finish34=viable34&&offer34==3;
    wire [4:0] square_id=NO_GLOBAL==0&&pos<15 ? pos-5'd6 : pos-5'd17;
    logic [2:0] quota;
    logic [13:0] center;
    always_comb begin
        origin=0;ox=0;oy=0;source_ok=1;last=0;
        case(phase)
            BASE:begin
                last=!visible?pos==(NO_GLOBAL!=0?0:1):(priority34?pos==30:(prior?pos==29:pos==28));
                case(pos)
                    0:origin=0;
                    1:origin=global_q;
                    2:oy=-1;
                    3:ox=-1;
                    4:ox=1;
                    5:oy=1;
                    15:begin origin=own;source_ok=column>0;end
                    16:origin=own;
                    26:begin origin=own;source_ok=column<19;end
                    27:origin=mode0;
                    28:origin=mode1;
                    29:begin origin=past;source_ok=prior;end
                    30:origin=tracked34;
                    default:begin
                        origin=NO_GLOBAL==0&&pos<15?global_q:own;
                        case(square_id)
                            0,3,6:ox=-1;
                            2,5,8:ox=1;
                            default:ox=0;
                        endcase
                        if(square_id<3)oy=-1;
                        if(square_id>5)oy=1;
                    end
                endcase
            end
            EXCHANGE,SPREAD:begin
                last=phase==EXCHANGE?(prior?pos==7:pos==5):(append36?(bridge36!=0?pos==7:pos==5):(finish34?pos==4:pos==3));
                origin=phase==SPREAD?refined_q[13:0]:(pos>=6?past:neighbor);
                if(phase==SPREAD&&pos>=4)begin
                    origin=tracked34;
                    source_ok=viable34;
                    if(pos==4)source_ok=viable34&&column>0;
                    if(pos==5)source_ok=viable34&&column<19;
                    if(pos==6)begin
                        origin=bridge36==2?tracked34:average_l36;
                        source_ok=bridge36==2?viable34&&column>1:accepted_l36;
                    end
                    if(pos==7)begin
                        origin=bridge36==2?tracked34:average_r36;
                        source_ok=bridge36==2?viable34&&column<18:accepted_r36;
                    end
                end else case(pos)
                    0,6:source_ok=column>0;
                    1,7:source_ok=column<19;
                    2:source_ok=cell_id>=20;
                    3:source_ok=cell_id<280;
                    4:if(phase==SPREAD)begin origin=tracked34;source_ok=finish34;end
                      else source_ok=column>1;
                    5:source_ok=column<18;
                    default:source_ok=0;
                endcase
            end
            WIDE:begin
                last=extra34?pos==5:pos==4;
                case(pos)
                    0:origin=extra34?tracked34:q[69:56];
                    5:origin=q[69:56];
                    1:origin=q[13:0];
                    2:origin=q[27:14];
                    3:origin=q[41:28];
                    default:origin=q[55:42];
                endcase
            end
            default:begin
                last=pos==7;
                origin=center;
                case(pos)
                    0:ox=-1;
                    1:ox=1;
                    2:oy=-1;
                    3:oy=1;
                    default:begin
                        ox=pos[1]?2'sd1:-2'sd1;
                        oy=pos[0]?2'sd1:-2'sd1;
                    end
                endcase
            end
        endcase
    end
    wire signed [7:0] next_x=$signed({origin[6],origin[6:0]})+{{6{ox[1]}},ox};
    wire signed [7:0] next_y=$signed({origin[13],origin[13:7]})+{{6{oy[1]}},oy};
    // Decouple the phase/origin mux and additions from comparison
    // against 32 dictionary entries. Hold both halves on backpressure.
    // PRE already knows BASE starts at zero. On entry to REFINE,
    // winner is stable and the first offset is always (-1,0).
    logic signed [7:0] x,y;
    logic staged,ok_q,last_q;
    always_ff @(posedge clk)begin
        if(reset)begin staged<=0;ok_q<=0;last_q<=0;x<=0;y<=0;end
        else if(state==PRE&&phase==BASE)begin
            staged<=1;ok_q<=1;last_q<=!visible;x<=0;y<=0;
        end else if(state==STORE&&phase==WIDE)begin
            staged<=1;ok_q<=1;last_q<=0;
            x<=$signed({winner[6],winner[6:0]})-8'sd1;
            y<=$signed({winner[13],winner[13:7]});
        end else if(state!=ENUMERATE)staged<=0;
        else if(advance)begin
            staged<=1;ok_q<=source_ok;last_q<=last;
            x<=next_x;y<=next_y;
        end
    end
    wire [7:0] norm=(x[7]?-x:x)+(y[7]?-y:y);
    wire limited=phase==EXCHANGE||phase==WIDE||phase==REFINE;
    wire blocked=size==32||(limited&&quota==6);
    assign offer_mv={y[6:0],x[6:0]};
    assign offer_id=size[4:0];
    assign cached=phase==BASE&&visible&&norm<=1;
    always_comb begin
        if(x[7])cached_cost=early[49:25];
        else if(x!=0)cached_cost=early[74:50];
        else if(y[7])cached_cost=early[99:75];
        else if(y!=0)cached_cost=early[124:100];
        else cached_cost=early[24:0];
    end

    // A single 32-way CAM serves one cell at a time. Reload four slots
    // per tick, with the length masking stale entries in the final word.
    logic [13:0] cam[0:31];
    wire [31:0] matches_mv;
    logic [2:0] line;
    wire [55:0] page;
    wire [5:0] length;
    wire insert=offer_valid&&offer_ready;
    wire [2:0] fetch=state==PRE?3'd0:line+1'b1;
    generate for(genvar i=0;i<32;i++)begin:entry
        assign matches_mv[i]=size>i&&cam[i]==offer_mv;
        always_ff @(posedge clk)begin
            if(state==RELOAD&&line==i[4:2])cam[i]<=page[14*(i%4)+:14];
            else if(insert&&offer_id==i[4:0])cam[i]<=offer_mv;
        end
    end endgenerate
    assign offer_valid=state==ENUMERATE&&staged&&ok_q&&!blocked&&
                       norm<=((phase<=EXCHANGE||!wide)?8'd31:8'd63)&&!(|matches_mv);
    assign batch_end=state==ENUMERATE&&advance&&staged&&(last_q||blocked);
    logic [31:0] pending;
    assign result_ready=state==SCORE;
    wire returned=result&&result_ready;
    wire priced=(insert&&cached)||returned;
    wire [4:0] price_id=returned?tag:offer_id;
    wire [24:0] price=returned?cost:cached_cost;
    dictionary13 store(.clk,.cell_id,.insert,.insert_id(offer_id),.motion(offer_mv),
        .priced,.price_id,.cost(price),.save_size(commit),.size,
        .line(fetch),.page,.length,.rd_en,.rd_cell,.rd_id,.rd_motion,.rd_cost,.rd_size);
    wire [31:0] rest=pending&~(32'd1<<tag);
    wire [31:0] pushed=pending|((insert&&!cached)?(32'd1<<offer_id):32'd0);
    always_ff @(posedge clk)begin
        if(reset)begin
            state<=IDLE;cell_id<=0;column<=0;phase<=BASE;pos<=0;
            line<=0;pending<=0;size<=0;quota<=0;winner<=0;win_cost<='1;win_id<=0;
            global_q<=0;prior<=0;center<=0;
        end else begin
            if(priced&&({price,price_id}<={win_cost,win_id}))begin
                winner<=returned?cam[tag]:offer_mv;
                win_cost<=price;win_id<=price_id;
            end
            case(state)
                IDLE,FINISH:if(start)begin
                    state<=INGEST;cell_id<=0;column<=0;global_q<=NO_GLOBAL!=0?14'd0:global_mv;prior<=has_previous;
                    phase<=BASE;
                end
                INGEST:if(take)begin
                    if(cell_id==299)begin state<=PRE;cell_id<=0;end
                    else cell_id<=cell_id+1'b1;
                end
                PRE:begin
                    line<=0;pos<=phase==BASE?2:0;quota<=0;size<=0;
                    win_cost<='1;win_id<='1;winner<=0;
                    state<=phase==BASE?ENUMERATE:RELOAD;
                end
                RELOAD:begin
                    if(line==0){win_cost,win_id,winner}<=phase==SPREAD?refined_q:initial_q;
                    line<=line+1'b1;
                    size<=length;
                    if({1'b0,line,2'b11}>=length-1'b1)state<=ENUMERATE;
                end
                ENUMERATE:if(advance)begin
                    pending<=pushed;
                    if(insert)begin
                        size<=size+1'b1;
                        if(limited)quota<=quota+1'b1;
                    end
                    pos<=next_pos;
                    if(batch_end)state<=pushed==0?STORE:SCORE;
                end
                SCORE:if(returned)begin
                    pending<=rest;
                    if(rest==0)state<=STORE;
                end
                STORE:begin
                    pos<=0;
                    if(phase!=WIDE)quota<=0;
                    if(phase==EXCHANGE||phase==WIDE)begin
                        phase<=phase+1'b1;state<=ENUMERATE;
                        if(phase==WIDE)begin center<=winner;pos<=1;end
                    end else if(phase==BASE&&cell_id==319)begin
                        phase<=EXCHANGE;cell_id<=0;column<=0;state<=PRE;
                    end else if(phase==REFINE&&cell_id==299)begin
                        phase<=SPREAD;cell_id<=0;column<=0;state<=PRE;
                    end else if(phase==SPREAD&&cell_id==299)state<=FINISH;
                    else begin
                        if(phase==REFINE)phase<=EXCHANGE;
                        cell_id<=cell_id+1'b1;column<=column==19?0:column+1'b1;
                        state<=PRE;
                    end
                end
                default:state<=IDLE;
            endcase
        end
    end
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset)begin
        assert(NO_GLOBAL!=0);
        assert(!start||state==IDLE||state==FINISH);
        assert(!rd_en||(complete&&rd_cell<320));
        assert(!result||(result_ready&&pending[tag]));
        assert(size<=32&&column<20&&cell_id<320);
        assert(!commit||(pending==0&&size!=0&&cam[0]==0));
        if(phase==SPREAD&&offer_valid) assert(offer_ready);
        assert(!insert||(size<32&&norm<=63));
    end
`endif
endmodule
