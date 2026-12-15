`timescale 1ns/1ps
module quant_lane (
    input logic clk, inter, dc, input logic [6:0] cutoff,
    input logic signed [17:0] coefficient,
    input logic [14:0] round_dc, round_ac, quant_dc, quant_ac, dequant_dc, dequant_ac,
    output logic signed [17:0] level,
    output logic signed [17:0] dequantized
);
    wire [17:0] magnitude = coefficient[17] ? 18'(-coefficient) : 18'(coefficient);
    wire [18:0] rounded = {1'b0, magnitude} + {4'b0, dc ? round_dc : round_ac};
    wire [14:0] step = dc ? dequant_dc : dequant_ac;
    logic [14:0] bounded, quant_q, step_q, step_qq;
    logic sign_q, sign_qq;
    (* use_dsp = "no" *) logic [29:0] product;
    (* use_dsp = "no" *) logic [28:0] inverse_product;
    logic [13:0] level_mag;
    logic sign_qqq;

    always_ff @(posedge clk) begin
        bounded <= ((inter && !dc && magnitude < 18'(cutoff)) ||
                    ({magnitude, 1'b0} < {4'b0, step})) ? 15'd0 :
                   (rounded > 32767 ? 15'd32767 : rounded[14:0]);
        quant_q <= dc ? quant_dc : quant_ac;
        step_q <= step;
        sign_q <= coefficient[17];
        product <= bounded * quant_q;
        step_qq <= step_q;
        sign_qq <= sign_q;
        inverse_product <= product[29:16] * step_qq;
        level_mag <= product[29:16];
        sign_qqq <= sign_qq;
    end
    assign level = sign_qqq ? -$signed({4'b0, level_mag}) : $signed({4'b0, level_mag});
    assign dequantized = sign_qqq ? -$signed(inverse_product[17:0]) :
                                     $signed(inverse_product[17:0]);
endmodule
