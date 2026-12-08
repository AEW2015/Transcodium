module av1_transform_quantize #(
    parameter int SIZE = 32
) (
    input  logic        clk, rst,
    input  logic        pixel_valid,
    output logic        pixel_ready,
    input  logic [31:0] samples, predictors,
    input  logic [7:0]  dc_qindex, ac_qindex,
    input  logic [5:0]  frequency_count,
    output logic        coeff_valid,
    input  logic        coeff_ready,
    output logic [4:0]  frequency_x, frequency_y,
    output logic        coeff_last,
    output logic signed [20:0] level [0:3], dequant [0:3]
);
    logic first_pixels;
    logic [7:0] block_dc, block_ac;
    logic [5:0] keep;
    logic raw_valid, raw_ready, raw_last;
    logic [4:0] raw_x, raw_y;
    logic signed [19:0] raw_coeff [0:3], selected_coeff [0:3];

    always_ff @(posedge clk) begin
        if (rst) begin
            first_pixels <= 1'b1;
        end else begin
            if (first_pixels && pixel_valid && pixel_ready) begin
                block_dc <= dc_qindex;
                block_ac <= ac_qindex;
                keep <= frequency_count;
                first_pixels <= 1'b0;
            end
            if (raw_valid && raw_ready && raw_last) first_pixels <= 1'b1;
        end
    end

    for (genvar lane = 0; lane < 4; ++lane) begin : pruning
        assign selected_coeff[lane] = {1'b0, raw_y} < keep && ({1'b0, raw_x} + 6'(lane)) < keep ?
                                      raw_coeff[lane] : 20'sd0;
    end

    av1_fdct_square #(.SIZE(SIZE)) transform (
        .clk, .rst, .pixel_valid, .pixel_ready, .samples, .predictors,
        .coeff_valid(raw_valid), .coeff_ready(raw_ready), .frequency_y(raw_y), .frequency_x(raw_x),
        .coeff(raw_coeff), .coeff_last(raw_last)
    );
    av1_qcoeff_square #(.TX32(SIZE == 32)) quantizer (
        .clk, .rst, .in_valid(raw_valid), .in_ready(raw_ready), .in_x(raw_x), .in_y(raw_y), .in_last(raw_last),
        .dc_qindex(block_dc), .ac_qindex(block_ac), .in_coeff(selected_coeff),
        .out_valid(coeff_valid), .out_ready(coeff_ready), .out_x(frequency_x), .out_y(frequency_y),
        .out_last(coeff_last), .out_level(level), .out_dequant(dequant)
    );
endmodule
