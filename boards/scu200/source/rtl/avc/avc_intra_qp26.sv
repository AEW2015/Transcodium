package avc_intra_fixed_math;
    typedef logic [3:0][31:0] vector4_t;
    typedef logic [15:0][31:0] vector16_t;

    function automatic vector4_t transform_axis(input vector4_t x, input bit inverse);
        int signed a, b, c, d;
        a = int'(x[0]);
        b = int'(x[1]);
        c = int'(x[2]);
        d = int'(x[3]);
        if (inverse) begin
            transform_axis[0] = a + c + b + (d >>> 1);
            transform_axis[1] = a - c + (b >>> 1) - d;
            transform_axis[2] = a - c - (b >>> 1) + d;
            transform_axis[3] = a + c - b - (d >>> 1);
        end else begin
            transform_axis[0] = a + b + c + d;
            transform_axis[1] = 2 * (a - d) + b - c;
            transform_axis[2] = a + d - b - c;
            transform_axis[3] = a - d - 2 * (b - c);
        end
    endfunction

    function automatic vector16_t transform4x4(input vector16_t x, input bit inverse);
        vector16_t rows;
        vector4_t column, computed;
        for (int row = 0; row < 4; row++)
            rows[row * 4 +: 4] = transform_axis(x[row * 4 +: 4], inverse);
        for (int col = 0; col < 4; col++) begin
            for (int row = 0; row < 4; row++)
                column[row] = rows[4 * row + col];
            computed = transform_axis(column, inverse);
            for (int row = 0; row < 4; row++)
                transform4x4[4 * row + col] = computed[row];
        end
    endfunction

    function automatic vector4_t hadamard2x2(input vector4_t x);
        int signed a, b, c, d;
        a = int'(x[0]);
        b = int'(x[1]);
        c = int'(x[2]);
        d = int'(x[3]);
        hadamard2x2[0] = a + b + c + d;
        hadamard2x2[1] = a - b + c - d;
        hadamard2x2[2] = a + b - c - d;
        hadamard2x2[3] = a - b - c + d;
    endfunction

    function automatic int scan_address(input int index);
        case (index)
            0, 1, 2: return (index == 2) ? 4 : index;
            3: return 8;
            4: return 5;
            5: return 2;
            6: return 3;
            7: return 6;
            8: return 9;
            9: return 12;
            10: return 13;
            11: return 10;
            12: return 7;
            13: return 11;
            14: return 14;
            default: return 15;
        endcase
    endfunction

    function automatic int factor_class(input int index);
        return (index & 1) + ((index >> 2) & 1);
    endfunction

    function automatic int signed quantize(
        input int signed coefficient, input int factor, input int shift
    );
        int magnitude;
        magnitude = ((coefficient < 0 ? -coefficient : coefficient) * factor +
                     (1 << (shift - 1))) >> shift;
        return coefficient < 0 ? -magnitude : magnitude;
    endfunction
endpackage

// Reconstructed borders are ordered left to right and top to bottom.
module avc_intra_dc_predict (
    input  logic       top_available,
    input  logic       left_available,
    input  logic [63:0] top,
    input  logic [63:0] left,
    output logic [31:0] predicted
);
    int t0, t1, l0, l1;

    always_comb begin
        t0 = 0;
        t1 = 0;
        l0 = 0;
        l1 = 0;
        for (int i = 0; i < 4; i++) begin
            t0 += int'(top[8 * i +: 8]);
            t1 += int'(top[8 * (i + 4) +: 8]);
            l0 += int'(left[8 * i +: 8]);
            l1 += int'(left[8 * (i + 4) +: 8]);
        end
        case ({top_available, left_available})
            2'b11: predicted = {8'((t1 + l1 + 4) >> 3), 8'((l1 + 2) >> 2),
                                8'((t1 + 2) >> 2), 8'((t0 + l0 + 4) >> 3)};
            2'b10: predicted = {2{{8'((t1 + 2) >> 2), 8'((t0 + 2) >> 2)}}};
            2'b01: predicted = {{2{8'((l1 + 2) >> 2)}}, {2{8'((l0 + 2) >> 2)}}};
            default: predicted = {4{8'd128}};
        endcase
    end
endmodule

module avc_intra_forward_qp26 (
    input  logic [127:0] samples,
    input  logic [7:0]   predicted,
    output logic [191:0] levels,
    output logic signed [15:0] dc
);
    import avc_intra_fixed_math::*;
    vector16_t residual, transformed;
    int address, factor;

    always_comb begin
        for (int i = 0; i < 16; i++)
            residual[i] = int'(samples[8 * i +: 8]) - int'(predicted);
        transformed = transform4x4(residual, 1'b0);
        dc = 16'(transformed[0]);
        for (int i = 0; i < 16; i++) begin
            address = scan_address(i);
            case (factor_class(address))
                0: factor = 10082;
                1: factor = 6554;
                default: factor = 4194;
            endcase
            levels[12 * i +: 12] = 12'(quantize(int'(transformed[address]), factor, 19));
        end
    end
endmodule

module avc_intra_reconstruct_qp26 (
    input  logic [191:0] levels,
    input  logic [7:0]   predicted,
    input  logic         chroma,
    input  logic signed [15:0] chroma_dc,
    output logic [127:0] samples
);
    import avc_intra_fixed_math::*;
    vector16_t coefficients, transformed;
    int address, factor;
    int signed result;

    always_comb begin
        for (int i = 0; i < 16; i++) begin
            address = scan_address(i);
            case (factor_class(address))
                0: factor = 208;
                1: factor = 256;
                default: factor = 320;
            endcase
            coefficients[address] = int'($signed(levels[12 * i +: 12])) * factor;
        end
        if (chroma) coefficients[0] = int'(chroma_dc);
        transformed = transform4x4(coefficients, 1'b1);
        for (int i = 0; i < 16; i++) begin
            result = int'(predicted) + ((int'(transformed[i]) + 32) >>> 6);
            if (result < 0) samples[8 * i +: 8] = 8'd0;
            else if (result > 255) samples[8 * i +: 8] = 8'd255;
            else samples[8 * i +: 8] = 8'(result);
        end
    end
endmodule

module avc_intra_chroma_dc_qp26 (
    input  logic [63:0] transformed_dc,
    output logic [47:0] levels,
    output logic [63:0] inverse_dc
);
    import avc_intra_fixed_math::*;
    vector4_t forward, hadamard, quantized, inverse;

    always_comb begin
        for (int i = 0; i < 4; i++)
            forward[i] = int'($signed(transformed_dc[16 * i +: 16]));
        hadamard = hadamard2x2(forward);
        for (int i = 0; i < 4; i++) begin
            quantized[i] = quantize(int'(hadamard[i]), 10082, 20);
            levels[12 * i +: 12] = 12'(quantized[i]);
        end
        inverse = hadamard2x2(quantized);
        for (int i = 0; i < 4; i++)
            inverse_dc[16 * i +: 16] = 16'(104 * int'(inverse[i]));
    end
endmodule
