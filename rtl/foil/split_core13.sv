`timescale 1ns/1ps
// One memory stream for the joined search, early scores and later requests.
// During scan use the shared13 input layout. During request put 9 clamped
// reference bytes low, 4 source bytes at bits 103:72. Hold valid and data
// until in_ready. Start the price search with go once complete is high.
// The dictionary read port is for inspection between complete and go.
module split_core13 #(parameter integer EARLY_REJECT=0,NO_GLOBAL=1)(
    input wire found34,finished34,input wire [8:0] cell34,input wire [13:0] aim34,
    output wire wide,fault,
    output wire [8:0] far_count,
    input wire override_previous,
    input wire [13:0] fallback_mv,
    input wire compensate,
    input wire [5:0] pred_cmd,
    output wire pred_done_word,
    output wire [31:0] pred_pixels,
    input wire clk,reset,start,cap1600,has_previous,
    input wire [13:0] global_mv,
    input wire word_valid,row_start,
    input wire [167:0] in_data,
    output wire in_ready,
    output logic scan,
    output wire request,
    output wire [1:0] plane,
    output wire signed [9:0] ref_x,ref_y,src_x,src_y,
    output wire src_visible,
    output wire [4:0] sample_id,
    input wire offer_ready,
    output wire complete,
    input wire go,
    output wire done,
    input wire [8:0] map_addr,
    output wire [13:0] map_mv,
    output wire [12:0] map_bits,
    output wire [3:0] passes,
    output wire pass_end,
    output wire [19:0] price,
    output wire [12:0] pass_bits,
    output wire trace_valid,
    output wire [8:0] index,
    output wire [13:0] trace_mv,
    input wire rd_en,
    input wire [8:0] rd_cell,
    input wire [4:0] rd_id,
    output wire [13:0] rd_motion,
    output wire [24:0] rd_cost,
    output wire [5:0] rd_size,
    output wire [8:0] cell_id,
    output wire [2:0] phase,
    output wire offer_valid,
    output wire [4:0] offer_id,
    output wire [13:0] offer_mv,
    output wire cached,
    output wire [24:0] cached_cost,
    output wire batch_end,result_ready,result,
    output wire [4:0] tag,
    output wire [24:0] cost,
    output wire [13:0] mode0,mode1,
    output wire commit,
    output wire [5:0] size,
    output wire [13:0] winner,
    output wire [24:0] win_cost,
    output wire [4:0] win_id,
    output wire joined,
    output wire [34:0] dx,dy,
    output wire signed [5:0] int_dx,int_dy,
    output wire [15:0] sad
);
    wire fetch_data,save_a,save_b;
    wire [8:0] idx_a,idx_b;
    wire [137:0] input_a,output_a;
    wire [124:0] input_b,output_b;
    wire [127:0] word_out;
    wire [124:0] scores;
    wire send,ready,accepted,scored;
    wire [8:0] tr_cell;
    wire [4:0] tr_id;
    wire tr_en,tr_done;
    logic started;
    wire [29:0] compact_dx,compact_dy;
    wire gate_done;
    // cap1600 remains a compatibility pin. The gate controls both
    // the proposal radius and the motion-price policy for this picture.
    range_gate gate(.clk,.reset(reset||start),.valid(joined&&accepted),
        .last(cell_id==299),.dx(int_dx),.dy(int_dy),.done(gate_done),
        .wide,.fault,.far_count);
    logic [13:0] candidate;
    assign done=tr_done&&started;
    assign in_ready=scan?ready:request;
    always_ff @(posedge clk)begin
        if(reset||start)begin
            scan<=start&&!reset;
            started<=0;candidate<=NO_GLOBAL!=0?14'd0:global_mv;
        end else begin
            if(joined&&accepted&&cell_id==299)scan<=0;
            if(go)started<=1;
        end
    end
    split_shared13 acquisition(.aperture(in_data),.compensate,.pred_cmd,.pred_done_word,.pred_pixels,.pred_samples(in_data[71:0]),.fetch_data,.save_a,.save_b,.idx_a,.idx_b,.input_a,.input_b,.output_a,.output_b,.compact_dx,.compact_dy,.clk,.reset,.word_valid(scan?word_valid:send),
        .row_start,.late(result_ready),.late_result(result),.late_tag(tag),.late_cost(cost),
        .in_data(scan?in_data[127:0]:word_out),.in_ready(ready),.out_valid(joined),
        .out_ready(accepted),.dx,.dy,.metric(),.probes(),.int_dx,.int_dy,.sad,.scores,.scored);
    strips13 scheduler(.clk,.reset,.start,.phase,.insert(offer_valid&&offer_ready&&!cached),
        .offer_id,.offer_mv,.batch_end,.pixels(in_data[103:0]),.valid(word_valid),
        .request,.plane,.ref_x,.ref_y,.src_x,.src_y,.src_visible,.word_out,.send,.sample_id);
    wire [13:0] target34;
    wire [3:0] power34;
    wire [2:0] offer34;
    motion_target34 target_memory(.clk,.found(found34),.cell_id(cell34),.target(aim34),
        .go,.finished(finished34),.index(tr_en?tr_cell:phase==4?idx_b:cell_id),.wide,
        .target34,.power34,.offer34);
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset&&(offer_valid||commit))assert(finished34);
`endif
    split_lists13 #(.NO_GLOBAL(NO_GLOBAL)) lists(.active36(power34[3]),.target34,.offer34,.fetch_data,.save_a,.save_b,.idx_a,.idx_b,.input_a,.input_b,.output_a,.output_b,.wide,.compact_dx,.compact_dy,.clk,.reset,.start,.global_mv,.has_previous,.in_valid(joined),
        .in_ready(accepted),.dx,.dy,.int_dx,.int_dy,.scores,.previous(override_previous?fallback_mv:map_mv),
        .cell_id,.phase,.offer_valid,.offer_ready,.offer_id,.offer_mv,.cached,.cached_cost,
        .batch_end,.result,.result_ready,.tag,.cost,.complete,.rd_en(rd_en||tr_en),
        .rd_cell(tr_en?tr_cell:rd_cell),.rd_id(tr_en?tr_id:rd_id),
        .rd_motion,.rd_cost,.rd_size,.mode0,.mode1,.commit,.size,.winner,.win_cost,.win_id);
    price13 #(.EARLY_REJECT(EARLY_REJECT)) pricing(.target34,.power34,.clk,.reset,.go,.global_mv(candidate),.cap1600(wide),
        .rd_en(tr_en),.rd_cell(tr_cell),.rd_id(tr_id),.rd_motion,.rd_cost,.rd_size,
        .done(tr_done),.map_addr(scan?cell_id:map_addr),.map_mv,.map_bits,.passes,
        .pass_end,.price,.pass_bits,.trace_valid,.index,.trace_mv);
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset)begin
        if(offer_valid||complete)assert(gate_done&&!fault);
        if(send)assert(ready&&result_ready);
        if(go)assert(complete&&!started);
        if(joined)assert(accepted&&scan&&scored);
        if(request)assert(!scan&&result_ready);
        if(rd_en)assert(!tr_en);
    end
`endif
endmodule

`timescale 1ns/1ps
// Drop-in distortion scorer for the frozen field-shrink experiment.
// Each Y plane visits 16 four-by-four groups, strip-major. Use the
// interpolation halo of the next plane for the five Walsh energies.
// Same stream throughput. Score out five clocks after the original engine.
module pair_lane33 #(parameter bit SIDE=0)(
 output wire [84:0] bands,output wire [27:0] weight,
 output wire [23:0] dc_low,output wire [3:0] phase,
 output wire ending, output wire [4:0] section,
 output wire [21:0] chroma, output wire write_uv,output wire second,
    input wire dual,compensate,shortcut24,
    input wire [5:0] pred_cmd,
    output wire pred_done_word,
    output wire [31:0] pred_pixels,
    input wire [71:0] pred_samples,
    input wire global_reset,
 input wire clk,reset,valid,first,visible,last_strip,
 input wire [1:0] plane,fx,fy,
 input wire [4:0] candidate,
 input wire [71:0] samples,
 input wire [31:0] source,
 output wire [4:0] sub_id
);
 // When scoring has drained, reuse this filter for the tile
 // prediction burst. An ordinary first-strip mark primes all taps.
 wire filter_valid;
 wire [31:0] predicted;
 wire pixel_valid=filter_valid&&!compensate;
 assign pred_done_word=filter_valid&&compensate;
 assign pred_pixels=predicted;
 motion_interp13 interp(.clk,.shortcut24(shortcut24&&!compensate),.reset(global_reset||(!compensate&&reset)),
     .in_valid(compensate?pred_cmd[5]:valid),.first(compensate?pred_cmd[4]:first),.in_ready(),
     .samples(compensate?pred_samples:samples),
     .phase_x(compensate?pred_cmd[3:2]:fx),.phase_y(compensate?pred_cmd[1:0]:fy),
     .out_valid(filter_valid),.out_ready(1'b1),.pixels(predicted));
`ifndef SYNTHESIS
 always_ff @(posedge clk)if(!global_reset)begin
    if(compensate)assert(reset&&!valid);
    if(pred_cmd[5])assert(compensate);
 end
`endif
 // Match source and payload tags to the three-stage filter.
 logic [31:0] src0,src1,src;
 logic [8:0] tag0,tag1,tag2,tag3;
 logic [1:0] p;
 logic [4:0] id;
 logic keep,last,pixels,pixels_q;
 logic signed [8:0] e[0:3];
 logic [7:0] a[0:3];
 wire [15:0] err_sq[0:3],src_sq[0:3];
 always_ff @(posedge clk)begin
    src0<=source;src1<=src0;src<=src1;
    tag0<={plane,candidate,visible,last_strip};tag1<=tag0;tag2<=tag1;tag3<=tag2;
    {p,id,keep,last}<=tag3;
    pixels_q<=!reset&&pixel_valid;
    pixels<=!reset&&pixels_q;
 end
 for(genvar i=0;i<4;i++)begin
   always_ff @(posedge clk)begin
     a[i]<=tag2[1]?src[8*i+:8]:0;
     e[i]<=tag2[1]?$signed({1'b0,src[8*i+:8]})-$signed({1'b0,predicted[8*i+:8]}):0;
   end
   assign err_sq[i]=16'(e[i]*e[i]);
   assign src_sq[i]=16'(a[i]*a[i]);
 end
 logic [17:0] sq,en;
 logic [9:0] sum;
 logic signed [10:0] diff;
 logic [1:0] parity;
 always_ff @(posedge clk)begin
    sq<=(18'(err_sq[0])+18'(err_sq[1]))+(18'(err_sq[2])+18'(err_sq[3]));
    en<=(18'(src_sq[0])+18'(src_sq[1]))+(18'(src_sq[2])+18'(src_sq[3]));
    sum<=(10'(a[0])+10'(a[1]))+(10'(a[2])+10'(a[3]));
    diff<=(11'(e[0])+11'(e[1]))+(11'(e[2])+11'(e[3]));
    parity<={e[3][0]^e[2][0],e[1][0]^e[0][0]};
 end
 logic [1:0] old_parity;
 logic [21:0] color;
 logic odd;
 wire [1:0] drop=odd?(old_parity^parity):0;
 wire [21:0] next_color=color+22'(sq)-22'(drop[1])-22'(drop[0]);
 logic [1:0] row;
 logic [3:0] pair_ix; wire [3:0] tile=dual?{pair_ix[2],SIDE,pair_ix[1:0]}:pair_ix;
 logic [19:0] sse,energy;
 logic [11:0] orig;
 logic signed [12:0] residual;
 wire signed [12:0] value=residual+13'(diff);
 wire group_end=pixels&&p==0&&row==3;
 logic signed [16:0] pr[0:4];
 wire [4:0] minus={tile[1]^tile[0],tile[1],tile[3]^tile[2],tile[3],1'b0};
 logic [19:0] gs,ge;
 logic [11:0] go_sum;
 logic signed [12:0] gr;
 logic [4:0] gid;
 logic tail,head;
 logic [3:0] step;
 always_ff @(posedge clk)begin
    if(reset)begin
       row<=0;pair_ix<=0;sse<=0;energy<=0;orig<=0;residual<=0;step<=0;
    end else begin
       if(step!=0)step<=step==8?0:step+1'b1;
       if(pixels&&p==0)begin
         row<=row+1'b1;
         if(group_end)begin
            gs<=sse+20'(sq);ge<=energy+20'(en);go_sum<=orig+12'(sum);gr<=value;
            tail<=last;head<=pair_ix==0;gid<=id;step<=1;
            for(int i=0;i<5;i++)begin
              pr[i]<=(pair_ix==0?17'sd0:pr[i])+(minus[i]?-(17'(value)):17'(value));
            end
            pair_ix<=dual ? {1'b0,pair_ix[2:0]+3'd1}:pair_ix+4'd1;sse<=0;energy<=0;orig<=0;residual<=0;
         end else begin
            sse<=sse+20'(sq);energy<=energy+20'(en);
            orig<=orig+12'(sum);residual<=value;
         end
       end
    end
 end
 // Time-share one signed square across variance, residual and projections.
 logic signed [16:0] operand;
 always_comb case(step)
   1:operand={5'd0,go_sum};
   2:operand=17'(gr);
   3:operand=pr[0];
   4:operand=pr[1];
   5:operand=pr[2];
   6:operand=pr[3];
   default:operand=pr[4];
 endcase
 wire [31:0] square=32'(operand*operand);
 logic [31:0] sq_r;
 logic [23:0] variance,low,savings;
 logic [27:0] weighted;
 wire [19:0] dc=sq_r[23:4];
 logic [19:0] adjust;
 always_ff @(posedge clk)if(step==3)adjust<=gs-(dc>>1);
 wire [23:0] unity={1'b0,adjust,3'd0};
 wire [23:0] addend=variance<16384?unity+{3'b0,adjust,1'b0}:
                    variance<65536?unity+24'(adjust):
                    variance<262144?unity:unity-24'(adjust);
 assign bands={pr[4],pr[3],pr[2],pr[1],pr[0]};
 assign weight=weighted;
 assign dc_low=low;
 assign phase=step;
 assign ending=tail;
 assign section=gid;
 assign chroma=next_color;
 assign write_uv=pixels&&last&&p!=0;
 assign second=p==2;
 assign sub_id=id;
 always_ff @(posedge clk)begin
    sq_r<=square;
    if(reset)begin odd<=0;color<=0;end
    else begin
       if(step==2)variance<={ge,4'b0}-sq_r[23:0];
       if(step==3)low<=(head?24'd0:low)+24'(dc);
       if(step==4)weighted<=(head?28'd0:weighted)+28'(addend);
       if(pixels&&p!=0)begin
          odd<=!odd;old_parity<=parity;color<=last?0:next_color;
       end
    end
 end
endmodule

`timescale 1ns/1ps
// Late search only. Adjacent four-wide strips visit the same rows.
// Raw lane accumulators must be merged before DC and chroma rounding.
module pair_score33(
  input wire dual,compensate,global_reset,
  input wire [5:0] pred_cmd,input wire [71:0] pred_samples,
  output wire pred_done_word,output wire [31:0] pred_pixels,
  input wire clk,reset,valid,first,visible,last_strip,shortcut24,
  input wire [1:0] plane,fx,fy,input wire [4:0] candidate,
  input wire [103:0] samples,input wire [63:0] source,
  output logic result,output logic [4:0] tag,output logic [24:0] distortion);
 wire [84:0] bands[0:1];
 wire [27:0] weight[0:1];
 wire [23:0] low[0:1];
 wire [3:0] phase[0:1];
 wire ending[0:1],uv[0:1],second[0:1];
 wire [4:0] section[0:1],sub_id[0:1];
 wire [21:0] color[0:1];
 wire [31:0] out_pix[0:1];
 wire out_v[0:1];
 assign pred_pixels=out_pix[0];
 assign pred_done_word=out_v[0];
 for(genvar k=0;k<2;k++)begin:lanes
   pair_lane33 #(.SIDE(k==1)) lane(.clk,.dual,.reset,.valid,.first,.visible(visible&&(k==0||dual)),.last_strip,
     .shortcut24,.plane,.fx,.fy,.candidate,.global_reset,
     .samples(samples[32*k+:72]),.source(source[32*k+:32]),
     .compensate(k==0&&compensate),.pred_cmd(k==0?pred_cmd:6'd0),.pred_samples,
     .pred_done_word(out_v[k]),.pred_pixels(out_pix[k]),
     .bands(bands[k]),.weight(weight[k]),.dc_low(low[k]),.phase(phase[k]),.ending(ending[k]),
     .section(section[k]),.chroma(color[k]),.write_uv(uv[k]),.second(second[k]),.sub_id(sub_id[k]));
 end
 wire [3:0] st=phase[0];
 wire [6:0] pos=st==1?0:st==2?17:st==3?34:st==4?51:68;
 wire signed [16:0] val0=bands[0][pos+:17],val1=bands[1][pos+:17];
 logic signed [16:0] total;
 logic [31:0] square;
 wire [23:0] penalty=st==3?4096:st[0]?16384:9216;
 wire [23:0] worth=square[31:8]>penalty?square[31:8]-penalty:0;
 logic [23:0] save;
 wire [23:0] dc=low[0]+low[1];
 wire [27:0] weight_sum=weight[0]+weight[1];
 wire [21:0] color_sum=color[0]+color[1];
 logic [27:0] base;
 wire [27:0] y_cost=base-{2'd0,save,2'b0};
 (* ram_style="distributed" *) logic [24:0] y[0:31];
 (* ram_style="distributed" *) logic [20:0] u[0:31];
 logic [20:0] v;
 logic [4:0] vid;
 logic push;
 always_ff @(posedge clk)begin
   total<=val0+val1;
   square<=32'(total*total);
   base<=weight_sum+{3'b0,dc[23:1],2'b0}+28'd4;
   if(ending[0]&&st>=3&&st<=7) save<=(st==3?24'd0:save)+worth;
   if(ending[0]&&st==8)y[section[0]]<=y_cost[27:3];
   if(uv[0]&&!second[0])u[sub_id[0]]<=color_sum[21:1];
   push<=!reset&&uv[0]&&second[0];
   v<=color_sum[21:1];vid<=sub_id[0];
   result<=!reset&&push;
   if(push)begin tag<=vid;distortion<=y[vid]+25'(u[vid])+25'(v); end
 end
endmodule
