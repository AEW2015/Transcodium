// Fourteen-stage elastic 4x4 intra residual pipeline. Raster lane zero is LSB.
// QP is component-mapped in 0..51. Input/output transfers use ready/valid.
// All stages advance together; output backpressure freezes the entire pipe.
// Latency is fourteen clocks without stalls. Initiation interval is one clock.
// Prediction must be supplied by the caller and must use reconstructed edges.
module p4v2_hevc_residual_4x4_pipeline #(parameter int FIXED_QP = -1) (
    input logic clk, reset,
    input logic in_valid,
    output logic in_ready,
    input logic [127:0] samples, prediction,
    input logic [5:0] qp,
    input logic luma,
    output logic out_valid,
    input logic out_ready,
    output logic [255:0] levels,
    output logic [127:0] reconstruction
);
    function automatic logic signed [7:0] basis(input logic is_luma, input integer r, c);
        begin
            if (is_luma) begin
                case (r*4+c)
                    0:basis=29; 1:basis=55; 2:basis=74; 3:basis=84;
                    4:basis=74; 5:basis=74; 6:basis=0; 7:basis=-74;
                    8:basis=84; 9:basis=-29; 10:basis=-74; 11:basis=55;
                    12:basis=55; 13:basis=-84; 14:basis=74; 15:basis=-29;
                    default:basis=0;
                endcase
            end else begin
                case (r*4+c)
                    0,1,2,3,8,11:basis=64;
                    4:basis=83;
                    5,12:basis=36;
                    6,15:basis=-36;
                    7,13:basis=-83;
                    9,10:basis=-64;
                    14:basis=83;
                    default:basis=0;
                endcase
            end
        end
    endfunction
    function automatic logic signed [15:0] quant(input logic [2:0] m);
        case(m)
            0:quant=26214; 1:quant=23302; 2:quant=20560;
            3:quant=18396; 4:quant=16384; default:quant=14564;
        endcase
    endfunction
    function automatic logic signed [7:0] dequant(input logic [2:0] m);
        case(m)
            0:dequant=40; 1:dequant=45; 2:dequant=51;
            3:dequant=57; 4:dequant=64; default:dequant=72;
        endcase
    endfunction
    function automatic logic signed [15:0] clip16(input logic signed [31:0] v);
        if (v > 32767) clip16=32767;
        else if (v < -32768) clip16=-32768;
        else clip16=v[15:0];
    endfunction

    // Register signed products before reducing each dot product. A 16 by 8
    // product fits 24 bits and the sum of four products fits 26 bits.
    typedef logic signed [23:0] product_t;
    typedef logic signed [25:0] sum_t;
    typedef logic [3:0][23:0] dot_products_t;

    function automatic sum_t add_products(input dot_products_t products);
        sum_t first_pair, second_pair;
        first_pair = sum_t'(product_t'(products[0])) + sum_t'(product_t'(products[1]));
        second_pair = sum_t'(product_t'(products[2])) + sum_t'(product_t'(products[3]));
        return first_pair + second_pair;
    endfunction

    logic [15:0][8:0] residual;
    dot_products_t [15:0] horizontal, vertical, inverse_vertical, inverse_horizontal;
    logic [15:0][15:0] h, fwd, scaled, inverted;
    logic [127:0] predictions [13];
    logic [12:0] component_luma;
    logic [5:0] quantizer;
    logic [3:0] qdiv [7];
    logic [2:0] qmod [7];
    logic [255:0] delayed_levels [6];
    logic [15:0][15:0] quant_magnitude;
    logic [15:0] quant_sign0, quant_sign1;
    logic [14:0] quant_factor;
    logic [15:0][30:0] quant_product;
    logic [31:0] quant_rounding;
    logic [15:0] nearest_luma;
    logic [4:0] quant_shift0, quant_shift1;
    logic [15:0][15:0] inverse_delta;
    logic [13:0] valid;
    logic advance;
    assign advance = !valid[13] || out_ready;
    assign in_ready = advance;
    assign out_valid = valid[13];

    integer x, y, k, stage_index;
    logic signed [31:0] transformed, magnitude, pixel;
    logic signed [15:0] level, delta;
    logic [4:0] quant_shift;

    always_ff @(posedge clk) begin
        if (reset) begin
            valid <= 0;
            levels <= 0;
            reconstruction <= 0;
        end else if (advance) begin
            valid <= {valid[12:0], in_valid};
            if (in_valid) begin
                quantizer <= FIXED_QP == 24 ? 6'd24 : qp;
                predictions[0] <= prediction;
                component_luma[0] <= luma;
                for (k=0; k<16; k=k+1)
                    residual[k] <= $signed({1'b0,samples[k*8 +: 8]}) -
                                   $signed({1'b0,prediction[k*8 +: 8]});
            end
            for (stage_index=1; stage_index<13; stage_index=stage_index+1) begin
                if (valid[stage_index-1]) begin
                    predictions[stage_index] <= predictions[stage_index-1];
                    component_luma[stage_index] <= component_luma[stage_index-1];
                end
            end
            if (valid[0]) begin
                qdiv[0] <= 4'(quantizer / 6'd6);
                qmod[0] <= 3'(quantizer % 6'd6);
                for (y=0; y<4; y=y+1)
                    for (x=0; x<4; x=x+1)
                        for (k=0; k<4; k=k+1)
                            horizontal[y*4+x][k] <= basis(component_luma[0],x,k) * $signed(residual[y*4+k]);
            end
            for (stage_index=1; stage_index<7; stage_index=stage_index+1) begin
                if (valid[stage_index]) begin
                    qdiv[stage_index] <= qdiv[stage_index-1];
                    qmod[stage_index] <= qmod[stage_index-1];
                end
            end
            if (valid[1]) begin
                for (k=0; k<16; k=k+1)
                    h[k] <= 16'((add_products(horizontal[k]) + 26'sd1) >>> 1);
            end
            if (valid[2]) begin
                for (y=0; y<4; y=y+1)
                    for (x=0; x<4; x=x+1)
                        for (k=0; k<4; k=k+1)
                            vertical[y*4+x][k] <= basis(component_luma[2],y,k) * $signed(h[k*4+x]);
            end
            if (valid[3]) begin
                for (k=0; k<16; k=k+1)
                    fwd[k] <= 16'((add_products(vertical[k]) + 26'sd128) >>> 8);
            end
            // Split quantization into signed magnitude, product/rounding,
            // then shift/sign/clip. Widths cover every 16-bit transform
            // coefficient and all QPs 0..51 without intermediate overflow.
            if (valid[4]) begin
                quant_shift0 <= 5'd19 + {1'b0,qdiv[3]};
                quant_factor <= 15'(quant(qmod[3]));
                for (k=0; k<16; k=k+1) begin
                    transformed = 32'($signed(fwd[k]));
                    quant_sign0[k] <= transformed < 0;
                    quant_magnitude[k] <= 16'(transformed < 0 ? -transformed : transformed);
                end
            end
            if (valid[5]) begin
                quant_shift1 <= quant_shift0;
                quant_rounding <= ((FIXED_QP == 24 && component_luma[5]) ? 32'd164 : 32'd171) << (quant_shift0 - 5'd9);
                quant_sign1 <= quant_sign0;
                // At QP24, 321 is the first magnitude whose product reaches
                // 2^23. Decide in parallel with the existing multiplier.
                for (k=0; k<16; k=k+1)
                    nearest_luma[k] <= component_luma[5] && quant_magnitude[k] >= 16'd321;
                for (k=0; k<16; k=k+1)
                    quant_product[k] <= quant_magnitude[k] * quant_factor;
            end
            if (valid[6]) begin
                for (k=0; k<16; k=k+1) begin
                    // Keep the existing first coefficient and chroma behavior.
                    magnitude = (32'({1'b0,quant_product[k]}) +
                                 ((FIXED_QP == 24 && (k == 0 || nearest_luma[k])) ? (32'd1 << 22) : quant_rounding)) >> quant_shift1;
                    delayed_levels[0][k*16 +: 16] <= clip16(quant_sign1[k] ? -magnitude : magnitude);
                end
            end
            for (stage_index=1; stage_index<6; stage_index=stage_index+1) begin
                if (valid[stage_index+6])
                    delayed_levels[stage_index] <= delayed_levels[stage_index-1];
            end
            if (valid[7]) begin
                for (k=0; k<16; k=k+1) begin
                    level = $signed(delayed_levels[0][k*16 +: 16]);
                    if (FIXED_QP == 24) begin
                        // For QP 24, quantized |level| <= 102 for any signed
                        // 16-bit fwd coefficient. The exact inverse scale is
                        // 320*level, within [-32640,32640]; two narrow shifts
                        // and one add replace the signed multiplier and clamp.
                        scaled[k] <= (level <<< 8) + (level <<< 6);
                    end else begin
                        scaled[k] <= clip16(((level * dequant(qmod[6]) <<< qdiv[6]) + 1) >>> 1);
                    end
                end
            end
            if (valid[8]) begin
                for (y=0; y<4; y=y+1)
                    for (x=0; x<4; x=x+1)
                        for (k=0; k<4; k=k+1)
                            inverse_vertical[y*4+x][k] <=
                                basis(component_luma[8],k,y) * $signed(scaled[k*4+x]);
            end
            if (valid[9]) begin
                for (k=0; k<16; k=k+1)
                    inverted[k] <= clip16((32'(add_products(inverse_vertical[k])) + 64) >>> 7);
            end
            if (valid[10]) begin
                for (y=0; y<4; y=y+1)
                    for (x=0; x<4; x=x+1)
                        for (k=0; k<4; k=k+1)
                            inverse_horizontal[y*4+x][k] <=
                                basis(component_luma[10],k,x) * $signed(inverted[y*4+k]);
            end
            // Register the inverse reduction and signed residual before
            // prediction addition and final 8-bit reconstruction clamp.
            if (valid[11]) begin
                for (k=0; k<16; k=k+1)
                    inverse_delta[k] <= clip16((32'(add_products(inverse_horizontal[k])) + 2048) >>> 12);
            end
            if (valid[12]) begin
                levels <= delayed_levels[5];
                for (k=0; k<16; k=k+1) begin
                    pixel = $signed({24'b0,predictions[12][k*8 +: 8]}) + 32'($signed(inverse_delta[k]));
                    if (pixel < 0) reconstruction[k*8 +: 8] <= 0;
                    else if (pixel > 255) reconstruction[k*8 +: 8] <= 255;
                    else reconstruction[k*8 +: 8] <= pixel[7:0];
                end
            end
        end
    end
endmodule
