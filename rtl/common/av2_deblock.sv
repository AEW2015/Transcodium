`timescale 1ns/1ps
// Serial AV2 luma boundary arithmetic. One sample is a pair at distance k.
// Width depends only on lines 0 and 3. Changes use the unmodified center
// pairs for each line. All state is overwritten before use on every group.
module av2_deblock(
    input wire clk,sample,last_line,
    input wire [2:0] k,
    input wire [7:0] p,r,
    input wire [5:0] q,side,
    input wire choose,measure_slope,prepare,product,initialize,step,scale_up,
    input wire [1:0] line_id,
    input wire [31:0] center_samples,
    output logic [2:0] width,
    output wire [43:0] changes
);
    logic signed [11:0] p0,r0,dp,dr,predict_p,predict_r;
    wire signed [11:0] here_p=$signed({4'b0,p});
    wire signed [11:0] here_r=$signed({4'b0,r});
    wire signed [11:0] delta_p=here_p-p0;
    wire signed [11:0] delta_r=here_r-r0;
    function automatic [10:0] modulus(input logic signed [11:0] a);
        modulus=a[11] ? -a[10:0] : a[10:0];
    endfunction
    wire [10:0] gap_p=modulus(k==1 ? delta_p+r0-p0 : here_p-predict_p);
    wire [10:0] gap_r=modulus(k==1 ? delta_r+p0-r0 : here_r-predict_r);
    logic [10:0] saved_p[1:6],saved_r[1:6];
    wire [11:0] pair_p={1'b0,saved_p[k]}+{1'b0,gap_p}+12'd1;
    wire [11:0] pair_r={1'b0,saved_r[k]}+{1'b0,gap_r}+12'd1;
    wire [10:0] curvature=pair_p>pair_r ? pair_p[11:1] : pair_r[11:1];
    logic [10:0] c2,c3,c4,c6;
    logic [9:0] jump;
    logic signed [12:0] slope;
    always_ff @(posedge clk) if(sample) begin
        if(k==0)begin
            p0<=here_p;r0<=here_r;
        end else begin
            if(k==1)begin
                dp<=delta_p;dr<=delta_r;
                predict_p<=here_p+delta_p;
                predict_r<=here_r+delta_r;

            end else begin
                predict_p<=predict_p+dp;
                predict_r<=predict_r+dr;
            end
            if(!last_line)begin
                saved_p[k]<=gap_p;
                saved_r[k]<=gap_r;
            end
            if(last_line)case(k)
                1:jump<=pair_p[10:1]+pair_r[10:1];
                2:c2<=curvature;
                3:c3<=curvature;
                4:c4<=curvature;
                6:c6<=curvature;
                default:;
            endcase
        end
    end

    // floor comparisons retain the strict inequalities of the reference.
    wire [11:0] qt={6'b0,q},st={6'b0,side};
    wire [11:0] q3=(qt<<1)+qt;
    wire [11:0] q45=(q3<<4)-q3;
    wire [11:0] s3=(st<<1)+st;
    wire [11:0] step_jump={2'b0,jump};
    logic [2:0] chosen;
    always_comb begin
        if(!(|q) || !(|side) || {1'b0,c2}>st)chosen=0;
        else if({1'b0,c2}>(st>>2) || step_jump>(qt<<2))chosen=1;
        else if({1'b0,c2}>(st>>3) || step_jump>q3 || {1'b0,c3}>(s3>>4))chosen=2;
        else if(step_jump>(q45>>4) || {1'b0,c4}>(st>>2))chosen=3;
        else if(step_jump>((qt<<1)+(qt>>1)) || {1'b0,c6}>(s3>>3))chosen=4;
        else chosen=6;
    end
    logic [11:0] cap;
    logic signed [7:0] weight;
    always_ff @(posedge clk) if(choose) begin
        width<=chosen;
        case(chosen)
            1:begin cap<=qt<<5;weight<=85;end
            2:begin cap<=(qt<<4)+(qt<<3)+qt;weight<=51;end
            6:begin cap<=(qt<<4)+(qt<<1);weight<=20;end
            default:begin cap<=(qt<<4)+q3;weight<=chosen==3 ? 37 : 28;end
        endcase
    end
    // The width is common to four lines. Compute one clamped slope
    // per line on the same multiplier, then step four lanes in parallel.
    wire signed [12:0] a=$signed({5'b0,center_samples[7:0]});
    wire signed [12:0] b=$signed({5'b0,center_samples[15:8]});
    wire signed [12:0] c=$signed({5'b0,center_samples[23:16]});
    wire signed [12:0] d=$signed({5'b0,center_samples[31:24]});
    wire signed [12:0] center=c-a;
    wire signed [12:0] outer=d-b;
    logic signed [12:0] bounded;
    wire signed [12:0] limit=$signed({1'b0,cap});
    wire signed [18:0] scale=bounded*weight;
    always_ff @(posedge clk) begin
        if(measure_slope)slope<=((center<<<1)+center-outer)<<<2;
        if(prepare)bounded<=slope>limit ? limit : slope< -limit ? -limit : slope;
    end
    for(genvar i=0;i<4;i++)begin: line
        logic signed [18:0] weighted;
        logic signed [20:0] sum;
        always_ff @(posedge clk)begin
            if(product && line_id==i)weighted<=scale;
            if(initialize)sum<=21'sd1024;
            else if(scale_up && k<width)sum<=sum+21'(weighted);
            else if(step && k<width)sum<=sum-21'(weighted);
        end
        assign changes[i*11+:11]={sum[20],sum[20:11]};
    end
endmodule
