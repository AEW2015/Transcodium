`timescale 1ns/1ps
// Six projections in DC-U, DC-V, vertical-U, horizontal-U, vertical-V, horizontal-V order.
// Evaluate one coefficient per clock during the 36-position luma scan.
// Y uses 8 units per mean sample. UV uses the same scale then divides
// the energy by four to account for 4:2:0 sampling.
module av2_uv_price #(parameter int SHIFT=2)(
    input wire clk,reset,start,alternate,
    input wire [7:0] price,
    input wire [11:0] step,
    input wire [71:0] projection,
    input wire [53:0] levels,
    input wire [2:0] rebate42,
    output logic [5:0] offer42,
    output logic [25:0] rescue42,
    output logic [5:0] keep,
    output logic [25:0] gain
);
`ifdef PRICING6_SWEEP
    logic [2:0] uvdc;
    initial if(!$value$plusargs("uvdc=%d",uvdc))uvdc=3'd3;
`else
    localparam logic [2:0] uvdc=3'd1;
`endif
`ifdef PRICING6_SWEEP
    logic [2:0] uvac;
    initial if(!$value$plusargs("uvac=%d",uvac))uvac=3'd3;
`else
    localparam logic [2:0] uvac=3'd1;
`endif
    // Six 6-cycle decisions fit before the 55-entry luma scan finishes.
    // Capture each level after committing the preceding flag, so index 3
    // and 5 retain the original dependency on their lower axis.
    logic [2:0] count,stage;
    logic signed [11:0] observed;
    logic signed [10:0] level;
    logic signed [23:0] product;
    logic signed [12:0] target;
    logic signed [13:0] impulse;
    logic signed [25:0] saving;
    logic [17:0] lambda;
    logic [4:0] estimate, bits;
    logic [25:0] rate;
    logic [11:0] unit;
    logic take,extra42;
    wire [2:0] index=count<6 ? count : 0;
    always_comb begin
        estimate=index>=2 ? (alternate ? 5'd13 : 5'd9) :
                             (alternate ? 5'd4 : 5'd6);
        if(index==3 || index==5) estimate=keep[index-1'b1] ? 5'd4 : estimate+5'd2;
        if(level>2 || level< -2)estimate=estimate+2;
        if(level>5 || level< -5)estimate=estimate+3;
    end
    wire signed [12:0] scaled=13'(product>>>3);
    // Payload and projection are stable until luma RDO is consumed.
    // Free-running stages avoid driving arithmetic pipeline enables.
    always_ff @(posedge clk)begin
        observed<=projection[index*12+:12];
        case(index)
            0: level<=levels[10:0];
            1: level<=levels[21:11];
            2: level<=11'($signed(levels[29:22]));
            3: level<=11'($signed(levels[37:30]));
            4: level<=11'($signed(levels[45:38]));
            default: level<=11'($signed(levels[53:46]));
        endcase
        product<=level*$signed({1'b0,unit});
        bits<=estimate;
        impulse<=14'(observed)*14'sd2-14'(scaled);
        target<=scaled;
        saving<=impulse*target;
        rate<=26'(lambda)*26'(bits);
    end
    // Discount the rate term independently of the distortion reported
    // to the outer loop. Only the two DC positions use the DC discount.
    wire [25:0] benefit=$unsigned(saving)>>SHIFT;
    // Additional ratios explore the space between one half and one quarter.
    wire [25:0] dc_rate=uvdc==5 ? (rate>>2)+(rate>>4) :
                        uvdc==6 ? (rate>>2)+(rate>>3) :
                        uvdc==7 ? (index==0 ? rate>>2 : rate>>1) :
                                  rate>>uvdc;
    wire [25:0] price_cut=index<2 ? dc_rate : rate>>uvac;
    always_ff @(posedge clk)begin
        take<=!saving[25] && benefit>price_cut;
        extra42<=!saving[25] && benefit>(price_cut>>rebate42);
        if(reset || start)begin offer42<=0;rescue42<=0;end
        else if(count<6 && stage==5 && extra42)begin
            offer42[index]<=1;
            rescue42<=rescue42+benefit;
        end
        if(reset)begin count<=6;stage<=0;keep<=0;gain<=0;end
        else if(start)begin
            count<=0;stage<=0;gain<=0;keep<=0;unit<=step;
            lambda<=18'(price)*18'(price)*18'd2;
        end else if(count<6)begin
            if(stage==5)begin
                count<=count+1'b1;stage<=0;
                if(take)begin
                    keep[index]<=1;
                    gain<=gain+benefit;
                end
            end else stage<=stage+1'b1;
        end
    end
endmodule
