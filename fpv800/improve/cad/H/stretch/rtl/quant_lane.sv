`timescale 1ns/1ps
module quant_lane (
    input logic clk, dc, input logic [8:0] cutoff,
    input logic signed [17:0] coefficient,
    input logic [14:0] round_dc, round_ac, quant_dc, quant_ac, dequant_dc, dequant_ac,
    output logic signed [17:0] level,
    output logic signed [17:0] dequantized
);
    wire negative = coefficient[17];
    wire [14:0] low_folded = coefficient[14:0] ^ {15{negative}};
    wire [15:0] magnitude = {1'b0, low_folded} + {15'd0, negative};
    // Magnitudes above 32767 pass both zero thresholds and saturate.
    // The carry handles -32768, whose upper coefficient bits match the sign.
    wire over_limit = (coefficient[16:15] != {2{negative}}) || magnitude[15];
    wire [15:0] rounded = {1'b0, magnitude[14:0]} + {1'b0, dc ? round_dc : round_ac};
    wire [14:0] step = dc ? dequant_dc : dequant_ac;
    wire suppressed = (!dc && magnitude[14:0] < {6'b0, cutoff}) ||
                      ({magnitude[14:0], 1'b0} < {1'b0, step});

    // Select signed constants before registering, so the inverse multiply
    // produces the signed reconstruction directly in the last stage.
    wire signed [15:0] positive_dc = $signed({1'b0, dequant_dc});
    wire signed [15:0] positive_ac = $signed({1'b0, dequant_ac});
    wire signed [15:0] signed_step = dc ? (negative ? -positive_dc : positive_dc) :
                                         (negative ? -positive_ac : positive_ac);

    logic [14:0] bounded, quant_q;
    logic signed [15:0] step_q, step_qq;
    logic sign_q, sign_qq, sign_qqq;
    logic dc_q, dc_qq;
    (* use_dsp = "yes" *) logic [29:0] product;
    (* use_dsp = "yes" *) logic signed [17:0] inverse_product;
    logic [13:0] level_mag, mapped;
    always_comb begin
        mapped = product[29:16];
        if (!dc_qq && product[29:20] == 0) begin
            case (product[19:16])
                4'd3: mapped[3:0] = 4'd2;
                4'd4, 4'd6: mapped[3:0] = 4'd5;
                4'd7, 4'd9: mapped[3:0] = 4'd8;
                4'd10, 4'd12: mapped[3:0] = 4'd11;
                4'd13: mapped[3:0] = 4'd14;
                default: ;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        bounded <= over_limit ? 15'd32767 : suppressed ? 15'd0 :
                   rounded[15] ? 15'd32767 : rounded[14:0];
        dc_q <= dc;
        dc_qq <= dc_q;
        quant_q <= dc ? quant_dc : quant_ac;
        step_q <= signed_step;
        sign_q <= negative;
        product <= bounded * quant_q;
        step_qq <= step_q;
        sign_qq <= sign_q;
        inverse_product <= $signed({1'b0, mapped}) * step_qq;
        level_mag <= mapped;
        sign_qqq <= sign_qq;
    end

    wire [14:0] folded_level = {1'b0, level_mag} ^ {15{sign_qqq}};
    wire signed [14:0] signed_level = $signed(folded_level + {14'd0, sign_qqq});
    assign level = {{3{signed_level[14]}}, signed_level};
    assign dequantized = inverse_product;
endmodule
