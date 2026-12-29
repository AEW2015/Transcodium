`timescale 1ns/1ps
// Drop-in distortion scorer for the frozen field-shrink experiment.
// Each Y plane visits 16 four-by-four groups, strip-major. Use the
// interpolation halo of the next plane for the five Walsh energies.
// Same stream throughput. Score out five clocks after the original engine.
module av2_batch8(
    input wire compensate,shortcut24,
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
 output logic result,
 output logic [4:0] tag,
 output logic [24:0] distortion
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
    if(compensate)assert(reset&&!valid&&!result);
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
 logic [3:0] tile;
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
       row<=0;tile<=0;sse<=0;energy<=0;orig<=0;residual<=0;step<=0;
    end else begin
       if(step!=0)step<=step==8?0:step+1'b1;
       if(pixels&&p==0)begin
         row<=row+1'b1;
         if(group_end)begin
            gs<=sse+20'(sq);ge<=energy+20'(en);go_sum<=orig+12'(sum);gr<=value;
            tail<=last;head<=tile==0;gid<=id;step<=1;
            for(int i=0;i<5;i++)begin
              pr[i]<=(tile==0?17'sd0:pr[i])+(minus[i]?-(17'(value)):17'(value));
            end
            tile<=tile+1'b1;sse<=0;energy<=0;orig<=0;residual<=0;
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
 wire [23:0] penalty=step==4?4096:step[0]?9216:16384;
 wire [23:0] worth=sq_r[31:8]>penalty?sq_r[31:8]-penalty:0;
 wire [23:0] saved=(step==4?24'd0:savings)+worth;
 // The next plane has at least 26 rows. Commit luma one cycle
 // later to separate the last projection from the final subtraction.
 logic [27:0] base_y;
 logic y_write,uv_write,v_plane;
 logic [4:0] y_id,uv_id;
 logic [20:0] color_q;
 wire [27:0] final_y=base_y-{2'b0,savings,2'b0};
 (* ram_style="distributed" *) logic [24:0] prev[0:31];
 wire [24:0] uv=prev[uv_id]+25'(color_q);
 always_ff @(posedge clk)begin
    sq_r<=square;
    result<=0;
    if(reset)begin odd<=0;color<=0;y_write<=0;uv_write<=0;end
    else begin
       if(step==2)variance<={ge,4'b0}-sq_r[23:0];
       if(step==3)low<=(head?24'd0:low)+24'(dc);
       if(step==4)weighted<=(head?28'd0:weighted)+28'(addend);
       if(tail&&step>=4&&step<=8)savings<=saved;
       base_y<=weighted+{3'd0,low[23:1],2'b0}+28'd4;
       y_write<=step==8&&tail;
       y_id<=gid;
       if(y_write)prev[y_id]<=final_y[27:3];
       else if(uv_write&&!v_plane)prev[uv_id]<=uv;
       uv_write<=pixels&&last&&p!=0;
       uv_id<=id;
       v_plane<=p==2;
       color_q<=next_color[21:1];
       if(pixels&&p!=0)begin
          odd<=!odd;old_parity<=parity;color<=last?0:next_color;
       end
       if(uv_write&&v_plane)begin result<=1;tag<=uv_id;distortion<=uv;end
    end
 end
`ifndef SYNTHESIS
 always_ff @(posedge clk)if(!reset)begin
    if(group_end)assert(last==(tile==15)&&(!(step>=1&&step<=3)||step==0));
    if(y_write)assert(!(uv_write&&!v_plane));
    if(pixels&&last&&p!=0)assert(odd);
 end
`endif
endmodule
