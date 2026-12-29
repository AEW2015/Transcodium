`timescale 1ns/1ps
// AV2 regular subpel interpolation, four pixels per active row. Each strip
// begins two source rows above its first target and includes three below.
// Horizontal and vertical phases are quarter-sample indices per plane.
module motion_interp13(
 input logic clk, reset,
 input logic in_valid, first, shortcut24,
 output logic in_ready,
 input logic [71:0] samples,
 input logic [1:0] phase_x,phase_y,
 output logic out_valid,
 input logic out_ready,
 output logic [31:0] pixels
);
 function automatic logic signed [20:0] dot(
    input logic [1:0] p,
    input logic signed [13:0] a,b,c,d,e,f);
    // Quarter phases share 19*(c+d) and add 36 times the nearer
    // center sample. Half phase doubles the shared result instead.
    // Start both shoulders at -7 and add two back on the far side.
    logic signed [20:0] center,shoulders,outer,near_center,far_side;
    logic signed [20:0] base19,extra,edges,extra_side,integer_tap;
    begin
      center=21'(c)+21'(d);
      shoulders=21'(b)+21'(e);
      outer=21'(a)+21'(f);
      near_center=p[1] ? 21'(d):21'(c);
      far_side=p[1] ? 21'(b):21'(e);
      base19=(center<<<4)+((center<<<1)+center);
      extra=p[0] ? (near_center<<<5)+(near_center<<<2):base19;
      extra_side=p[0] ? far_side<<<1:0;
      edges=(outer+extra_side)+(shoulders-(shoulders<<<3));
      integer_tap=21'(c);
      dot=p==0 ? integer_tap<<<6 : (base19+extra)+edges;
    end
 endfunction
 // Isolate the dynamic reference word selector from the two
 // interpolation axes. The first five rows prime each new strip.
 logic [2:0] depth;
 logic [71:0] pixel_q;
 logic [1:0] fx_q,fy_q,fy_h;
 logic active_q,active_h,visible_q,visible_h;
 logic fast_q24,fast_h24;
 assign in_ready=!out_valid||out_ready;
 always_ff @(posedge clk)begin
   if(reset)begin
      depth<=0;out_valid<=0;active_q<=0;active_h<=0;visible_q<=0;visible_h<=0;
   end else if(in_ready)begin
      fast_q24<=shortcut24;
      fast_h24<=fast_q24;
      active_q<=in_valid;
      active_h<=active_q;
      pixel_q<=samples;fx_q<=phase_x;fy_q<=phase_y;fy_h<=fy_q;
      visible_q<=in_valid&&!first&&depth==5;
      visible_h<=visible_q;
      out_valid<=visible_h;
      if(in_valid)begin
         if(first)depth<=1;
         else if(depth<5)depth<=depth+1'b1;
      end
   end
 end
 for(genvar lane=0;lane<4;lane++)begin : filter
    wire signed [13:0] s[0:5];
    for(genvar j=0;j<6;j++)assign s[j]={6'b0,pixel_q[(lane+j)*8+:8]};
    logic signed [13:0] old[0:4];
    wire signed [20:0] h=dot(fx_q,s[0],s[1],s[2],s[3],s[4],s[5]);
    wire signed [13:0] rounded=14'((h+21'sd2)>>>2);
    logic signed [13:0] line_q;
    always_ff @(posedge clk)if(in_ready&&active_q)line_q<=rounded;
    // Horizontal rounding is unchanged. Identity vertical phase has
    // only the central coefficient (64). The new lane already holds it.
    wire signed [20:0] normal24=dot(fy_h,old[4],old[3],old[2],old[1],old[0],line_q);
    wire signed [20:0] now24=$signed({line_q[13],line_q,6'b0});
    wire signed [20:0] v=(fast_h24 ? now24 : normal24)+21'sd512;
    always_ff @(posedge clk)if(active_h && in_ready)begin
      old[0]<=line_q;
      for(int i=1;i<5;i++)old[i]<=old[i-1];
      pixels[lane*8+:8]<=v[20]?0:|v[19:18]?255:v[17:10];
    end
 end
`ifndef SYNTHESIS
 always_ff @(posedge clk) if(!reset&&in_ready&&in_valid&&shortcut24)
    assert(phase_y==0 && !first && depth==5);
`endif
endmodule
