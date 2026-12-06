`timescale 1ns/1ps

// Main 8-bit 4:2:0 inverse quantization with the flat scaling matrix.
// The caller supplies luma QP in 0..51 and transform log2 in 2..5.
module hevc_inverse_quant (
    input logic clk, reset,
    input logic config_valid,
    output logic config_ready,
    input logic [5:0] luma_qp,
    input logic chroma,
    input logic signed [6:0] chroma_offset,
    input logic [2:0] log2_size,
    input logic coeff_valid,
    output logic coeff_ready,
    input logic [4:0] coeff_x, coeff_y,
    input logic signed [15:0] coeff_level,
    output logic dequant_valid,
    input logic dequant_ready,
    output logic [4:0] dequant_x, dequant_y,
    output logic signed [15:0] dequant_level
);
    function automatic logic [5:0] component_qp(
        input logic [5:0] qy, input bit is_chroma, input logic signed [6:0] offset
    );
        int signed candidate;
        candidate = int'(qy) + int'(offset);
        if (!is_chroma) return qy;
        if (candidate < 0) return 0;
        if (candidate < 30) return 6'(candidate);
        if (candidate > 57) return 51;
        if (candidate > 43) return 6'(candidate - 6);
        case (candidate)
            30,31,32,33,34: return 6'(candidate - 1);
            default: return 6'(33 + (candidate - 34) / 2);
        endcase
    endfunction

    function automatic logic signed [15:0] inverse_scale(input logic [5:0] qp);
        logic signed [15:0] base;
        case (qp % 6)
            0: base = 40;
            1: base = 45;
            2: base = 51;
            3: base = 57;
            4: base = 64;
            default: base = 72;
        endcase
        return base <<< (qp / 6);
    endfunction

    logic configured;
    logic signed [15:0] factor;
    logic [2:0] shift;
    logic signed [31:0] product, rounded;
    wire output_available = !dequant_valid || dequant_ready;
    assign config_ready = !reset && output_available;
    assign coeff_ready = !reset && configured && !config_valid && output_available;
    assign product = coeff_level * factor;
    // With a flat weight of 16, cancel that factor against the rounding shift.
    assign rounded = (product + (32'sd1 <<< (shift - 1'b1))) >>> shift;

    always_ff @(posedge clk) begin
        if (reset) begin
            configured <= 0;
            dequant_valid <= 0;
        end else if (output_available) begin
            dequant_valid <= coeff_valid && coeff_ready;
            if (config_valid) begin
                configured <= 1;
                factor <= inverse_scale(component_qp(luma_qp, chroma, chroma_offset));
                shift <= log2_size - 1'b1;
            end else if (coeff_valid && coeff_ready) begin
                dequant_x <= coeff_x;
                dequant_y <= coeff_y;
                if (rounded > 32767) dequant_level <= 16'sh7fff;
                else if (rounded < -32768) dequant_level <= 16'sh8000;
                else dequant_level <= rounded[15:0];
            end
        end
    end
endmodule
