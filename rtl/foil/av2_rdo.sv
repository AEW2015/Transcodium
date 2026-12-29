`timescale 1ns/1ps
// Quantized 16x16 DCT_DCT inter residual. Scan the 54 ACs after DC,
// pricing each coefficient against omission. Retain the prefix with
// the largest distortion saving after the estimated EOB and skip costs.
// A spatial code value is 8 score units. Each lambda unit is 1/64 MSE.
module av2_rdo #(
    parameter int STEP=49
) (
    output wire [5:0] scan13,
    input wire [18:0] coeff13,
    input wire omit13,
    input wire [2:0] stale,
    input wire [14:0] activity,
    input wire [2:0] model,
    input wire half34,alternate,
    output logic [25:0] block_gain,
    input wire [11:0] quant_step,
    input wire clk, reset, start,
    input wire [7:0] deadzone,
    input wire [10:0] dc, dc_amp,
    input wire [431:0] ac,
    input wire [593:0] amplitudes,
    output logic [431:0] selected,
    output logic [10:0] dc_out,
    output logic valid
);
    logic [5:0] index;
    logic busy, evaluate;
    logic [431:0] coeffs, chosen;
    logic [593:0] amp;
    logic [17:0] lambda;
    logic [10:0] dc_saved;
    logic signed [25:0] subtotal,best;
    assign scan13=index;
    wire [7:0] raw = index==0 ? dc_saved[7:0] : omit13 ? 8'd0 : coeff13[7:0];
    wire [7:0] mag = raw[7] ? -raw : raw;
    wire [10:0] obs = index==0 ? dc_amp : coeff13[18:8];
    // Old parallel paths have no synthesized consumers. Keep them as a cycle oracle.
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset && busy && index!=0)begin
        assert(raw==coeffs[7:0]);
        assert(obs==amp[10:0]);
    end
`endif
    logic [7:0] magnitude_d, raw_d, raw_dd;
    logic [10:0] obs_d, obs_dd;
    logic [11:0] dequant, dequant_d;
    logic [5:0] pos0, pos1, pos2;
    logic [4:0] bits_d, bits_dd;
    logic [5:0] overhead_d, overhead_dd;
    logic signed [12:0] improvement_d;
    logic [25:0] price_d, header_d;
    logic v0, v1, v2;
    logic [7:0] raw_ddd;
    wire [11:0] scaled = 12'(magnitude_d)*12'(quant_step[11:4]);
    wire signed [12:0] improvement = $signed({1'b0,obs_dd,1'b0})-$signed({1'b0,dequant});
    // Alternate penalizes new AC-bearing blocks less, but charges
    // DC more. Re-measure real bytes before committing.
    wire [4:0] original = (alternate ? (index==0 ? 5'd3 : 5'd4) :
                                     (index==0 ? 5'd2 : 5'd4)) +
        (mag<2 ? 5'd0 : mag<3 ? 5'd1 : mag<5 ? 5'd2 : mag<8 ? 5'd4 : mag<14 ? 5'd6 : 5'd9);
    logic [25:0] saved, running, pending;
    wire [5:0] original_header = alternate ?
        (index==0 ? 6'd3 : index<3 ? 6'd5 : index<6 ? 6'd6 :
         index<10 ? 6'd8 : index<15 ? 6'd10 : index<21 ? 6'd13 :
         index<28 ? 6'd16 : 6'd19) : index==0 ? 6'd3 : index<3 ? 6'd6 :
                          index<6 ? 6'd8 : index<10 ? 6'd10 :
                          index<15 ? 6'd13 : index<21 ? 6'd16 : index<28 ? 6'd19 : 6'd22;
    // Rate estimates in whole bits. Final selection still requires the
    // measured native stream to fit the current picture allowance.
    wire [4:0] bits = model==1 ? (index==0 ? original+2 : original-1) :
                      model==2 ? (index==0 ? original-1 : original+2) :
                      model==3 ? (index==0 ? original : original+1) :
                      model==4 ? (index==0 ? original+1 : original-2) :
                      model==5 ? (mag<2 ? original : original+2) :
                      model==6 ? (mag<2 ? original : original-1) : original;
    wire [5:0] overhead = model==1 && index>0 ? original_header-(original_header>>2) :
                         model==2 && index>0 ? original_header+(original_header>>2) :
                         model==3 && index>0 ? original_header-(original_header>>1) :
                         model==4 && index>0 ? original_header+(original_header>>1) : original_header;
    logic signed [25:0] gain;
    logic [25:0] price, header;
    logic [5:0] position;
    logic [7:0] level;
    logic signed [25:0] net;
    logic [25:0] cost, cost_d;
    logic signed [25:0] candidate;
    logic [5:0] idx, pos, pos_d, tail;
    logic [7:0] quant;
    logic accumulate, compare_score, record_score, emit;
`ifdef PRICING6_SWEEP
    logic [2:0] ydc;
    initial if(!$value$plusargs("ydc=%d",ydc))ydc=3'd0;
`else
    localparam logic [2:0] ydc=3'd0;
`endif
    // Model 7 uses half-bit headers. Adjust only its DC-only candidate.
    wire [5:0] cut=(model==7 && index==0) ? {3'd0,ydc} : 0;
    // Spatial masking is applied to residual cost only. The signaled
    // quantizer stays uniform and the decoder needs no activity map.
`ifdef INTER8_SWEEP
    logic [2:0] aq8, freq8;
    initial begin
        if(!$value$plusargs("aq8=%d",aq8))aq8=0;
        if(!$value$plusargs("freq8=%d",freq8))freq8=0;
    end
`else
    localparam logic [2:0] aq8=0, freq8=0;
`endif
    // 2*p*(p-1) equals floor(2*(p-.5)^2). This remains one 8x8
    // product, with the second multiplicand settled before block 0.
    logic [7:0] price34;
    wire [7:0] under34=half34 && deadzone>0 && deadzone<=63 ?
             deadzone-1'b1 : deadzone;
    always_ff @(posedge clk)price34<=under34;
`ifndef SYNTHESIS
    always_ff @(posedge clk)if(!reset&&start)assert(price34==under34);
`endif
    wire [17:0] base_lambda=18'(deadzone)*18'(price34)*18'd2;
    wire [17:0] mild=base_lambda>>2;
    wire [17:0] large_step=base_lambda>>1;
    wire flat=activity<384;
    wire textured=activity>=1440;
    wire [17:0] step8=aq8[1] ? large_step:mild;
    wire protect8=aq8[0] ? flat:textured;
    wire discount8=aq8[0] ? textured:flat;
    wire [17:0] weighted=aq8==0 || deadzone>63 ? base_lambda :
        aq8>=4 ? (activity<256 ? base_lambda-large_step :
                  activity<768 ? base_lambda-mild : activity<1920 ? base_lambda : base_lambda+mild) :
        protect8 ? base_lambda-step8 : discount8 ? base_lambda+step8 : base_lambda;
    // Compensate for the high cost of a new EOB group, or increase
    // the penalty on isolated high-frequency coefficients.
    wire [17:0] reduction=lambda>>2;
    wire [17:0] shaped=pos1==0 || deadzone>63 ? lambda :
        freq8==1 ? (pos1<6 ? lambda : lambda-reduction) :
        freq8==2 ? (pos1<6 ? lambda : lambda+reduction) :
        freq8==3 ? (pos1<6 ? lambda+reduction : lambda-reduction) :
        freq8==4 ? lambda-reduction :
        freq8==5 ? (pos1<6 ? lambda-reduction : lambda+reduction) :
        freq8==6 ? (pos1<3 ? lambda : pos1<15 ? lambda-reduction : lambda-(lambda>>1)) :
        freq8==7 ? lambda+reduction : lambda;
    // Estimate arithmetic cost from lengths recovered by the AVM trace.
    // A nonzero AC pays a fixed increment. The last position determines
    // the price of starting the sequence and coding its zero runs.
`ifdef TEXTURE9_SWEEP
    logic [2:0] rd9,refresh9;
    initial begin
        if(!$value$plusargs("rd9=%d",rd9)) rd9=1;
        if(!$value$plusargs("refresh9=%d",refresh9)) refresh9=0;
    end
`else
    localparam logic [2:0] rd9=3'd0,refresh9=3'd1;
`endif
    wire new_model=model==4 && rd9!=0;
    wire [4:0] magnitude_cost=mag<=1 ? 0 : mag<=2 ? 2 : mag<=3 ? 3 :
                              mag<=5 ? 5 : mag<=7 ? 6 : mag<=13 ? 7 : 10;
    wire [5:0] compact=index<3 ? 7 : index<6 ? 8 : index<10 ? 9 :
                        index<15 ? 10 : index<21 ? 11 : index<28 ? 12 :
                        index<36 ? 13 : index<45 ? 16 : 18;
    wire [5:0] steep=index<3 ? 9 : index<6 ? 10 : index<10 ? 12 :
                      index<15 ? 15 : index<21 ? 18 : index<28 ? 22 :
                      index<36 ? 25 : index<45 ? 29 : 33;
    wire difficult9=deadzone>=11;
    wire [5:0] ac_cost=(rd9==2 || (rd9>=3 && difficult9)) ? steep : compact;
    wire [4:0] increment=rd9==2 || (rd9>=3 && difficult9) ? 5'd3 : 5'd4;
    wire [4:0] token_cost=index==0 ? (rd9==4 ? 5'd2 : 5'd1) :
                          rd9==5 ? 5'd2 : increment;
    wire [4:0] bits9=new_model ? token_cost+magnitude_cost : bits;
    wire [5:0] dc_cost=rd9==6 ? 6'd8 : rd9==7 ? 6'd3 : 6'd5;
    wire [5:0] overhead9=!new_model ? overhead-cut :
                   index==0 ? dc_cost+6'(alternate) :
                   alternate ? ac_cost-(ac_cost>>2) : ac_cost;
    // Read only committed age. A repeated trial of the same frame must
    // use the same age as the eventual committed pass.
    wire due9=stale>=3;
    wire [17:0] discount9=refresh9[0] ? (weighted>>2) : (weighted>>1);
    wire scale9=refresh9==1 || refresh9==2 ? due9 :
                refresh9==3 || refresh9==4 ? stale>=6 :
                refresh9==5 || refresh9==6 ? stale<=1 : 1'b0;
    wire [17:0] lambda9=model!=4 || deadzone>63 ? weighted :
               scale9 ? weighted-discount9 :
               refresh9==7 ? (stale==0 ? weighted+(weighted>>1) :
                              due9 ? weighted-(weighted>>1) : weighted) : weighted;
    wire profitable = !net[25] && |net;
    wire [5:0] cutoff = tail;
    wire [431:0] shifted = {profitable ? quant : 8'd0,chosen[431:8]};
    always_ff @(posedge clk) begin
        if (reset) begin
            busy<=0; v0<=0; v1<=0; v2<=0; evaluate<=0; accumulate<=0; compare_score<=0; record_score<=0; emit<=0; valid<=0;
        end else begin
            valid <= emit;
            accumulate <= evaluate;
            compare_score <= accumulate;
            record_score <= compare_score;
            emit <= record_score && (pos_d==54);
            v0<=busy;
            v1<=v0;
            v2<=v1;
            evaluate<=v2;
            if (busy) begin
                magnitude_d<=mag; obs_d<=obs; raw_d<=raw;
                pos0<=index; bits_d<=bits9; overhead_d<=overhead9;
            end
            if (v0) begin
                dequant<=scaled; obs_dd<=obs_d; raw_dd<=raw_d;
                pos1<=pos0; bits_dd<=bits_d; overhead_dd<=overhead_d;
            end
            if (v1) begin
                improvement_d<=improvement; dequant_d<=dequant;
                pos2<=pos1; raw_ddd<=raw_dd;
                price_d<=shaped*bits_dd; header_d<=shaped*overhead_dd;
            end
            if (v2) begin
                position<=pos2; level<=raw_ddd;
                gain<=improvement_d*$signed({1'b0,dequant_d});
                price<=price_d; header<=header_d;
            end
            if (start) begin
                busy<=1;
                dc_saved<=dc;
                coeffs<=ac;
                amp<=amplitudes;
                index<=0;
                running<=0; block_gain<=0; subtotal<=0; best<=0; tail<=0;
                lambda<=lambda9;
            end
            if (busy) begin
                if (index!=0) begin
                    coeffs<={8'd0,coeffs[431:8]};
                    amp<={11'd0,amp[593:11]};
                end
                index<=index+1'b1;
                if (index==54) busy<=0;
            end
            if (evaluate) begin
                saved <= gain; net <= gain-$signed(price);
                idx <= position;
                cost <= header;
                quant <= level;
            end
            if (accumulate) begin
                pos <= idx;
                cost_d <= cost;
                if (idx==0) dc_out<=profitable ? dc_saved : 0;
                else chosen<=shifted;
                if (profitable) running<=running+saved;
                if (profitable) subtotal<=subtotal+net;
            end
            if (compare_score) begin
                pending<=running; candidate<=subtotal-$signed(cost_d);
                pos_d<=pos;
            end
            if (record_score && candidate>best) begin
                block_gain<=pending; best<=candidate;
                tail<=pos_d;
            end
            if (emit) begin
                if (best==0) dc_out<=0;
                for (int i=0;i<54;i++)
                    selected[i*8+:8]<=cutoff>6'(i) ? chosen[i*8+:8] : 0;
            end
        end
    end
endmodule
