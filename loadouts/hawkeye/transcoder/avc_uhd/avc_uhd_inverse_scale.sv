// H.264 8-bit residual coefficient scaling. The matrix weight is supplied
// in raster order from the active SPS/PPS scaling list.
module avc_uhd_inverse_scale (
    input  logic                clk, reset,
    input  logic                in_valid,
    output logic                in_ready,
    input  logic                size8, dc_prescaled,
    input  logic [2:0]          row, column,
    input  logic [5:0]          qp,
    input  logic [7:0]          weight,
    input  logic signed [15:0]  level,
    output logic                out_valid,
    input  logic                out_ready,
    output logic signed [15:0]  scaled,
    output logic                scale_error
);
    typedef logic signed [35:0] wide_t;
    localparam logic [107:0] ADJUST_4 = {
        6'd23,6'd29,6'd18, 6'd20,6'd25,6'd16, 6'd18,6'd23,6'd14,
        6'd16,6'd20,6'd13, 6'd14,6'd18,6'd11, 6'd13,6'd16,6'd10
    };
    localparam logic [215:0] ADJUST_8 = {
        6'd43,6'd46,6'd34,6'd58,6'd32,6'd36, 6'd38,6'd40,6'd30,6'd51,6'd28,6'd32,
        6'd33,6'd35,6'd26,6'd45,6'd25,6'd28, 6'd31,6'd33,6'd24,6'd42,6'd23,6'd26,
        6'd26,6'd28,6'd21,6'd35,6'd19,6'd22, 6'd24,6'd25,6'd19,6'd32,6'd18,6'd20
    };

    logic weighted_valid, product_valid, weighted_error, product_error;
    logic [5:0] factor;
    logic signed [4:0] weighted_shift, product_shift;
    logic signed [23:0] weighted;
    logic signed [30:0] product;
    wide_t value;

    wire result_advance = !out_valid || out_ready;
    wire product_advance = !product_valid || result_advance;
    assign in_ready = !reset && (!weighted_valid || product_advance);

    function automatic logic [5:0] normalization(input logic eight, input logic [2:0] remainder,
                                                    input logic [1:0] y, x);
        int unsigned class_id;
        if (!eight) begin
            class_id = (y[0] == x[0]) ? int'(y[0]) : 2;
            return ADJUST_4[6 * (3 * int'(remainder) + class_id)+:6];
        end
        if (y == 0 && x == 0) class_id = 0;
        else if (y[0] && x[0]) class_id = 1;
        else if (y == 2 && x == 2) class_id = 2;
        else if ((y == 0 && x[0]) || (x == 0 && y[0])) class_id = 3;
        else if ((y == 0 && x == 2) || (x == 0 && y == 2)) class_id = 4;
        else class_id = 5;
        return ADJUST_8[6 * (6 * int'(remainder) + class_id)+:6];
    endfunction

    always_comb begin
        if (product_shift >= 0)
            value = wide_t'(product) <<< product_shift;
        else
            value = (wide_t'(product) + (36'sd1 <<< (-product_shift - 1))) >>> -product_shift;
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            weighted_valid <= 0;
            product_valid <= 0;
            out_valid <= 0;
        end else begin
            if (in_ready) begin
                weighted_valid <= in_valid;
                if (in_valid) begin
                    weighted_error <= qp > 51 || (!size8 && (row[2] || column[2])) ||
                                      (dc_prescaled ? (size8 || row != 0 || column != 0) : weight == 0);
                    weighted <= dc_prescaled ? 24'(level) : level * $signed({1'b0, weight});
                    weighted_shift <= dc_prescaled ? 5'sd0 : 5'(qp / 6'd6) - (size8 ? 5'sd6 : 5'sd4);
                    factor <= dc_prescaled ? 6'd1 : normalization(size8, 3'(qp % 6'd6), row[1:0], column[1:0]);
                end
            end
            if (product_advance) begin
                product_valid <= weighted_valid;
                if (weighted_valid) begin
                    product <= weighted * $signed({1'b0, factor});
                    product_shift <= weighted_shift;
                    product_error <= weighted_error;
                end
            end
            if (result_advance) begin
                out_valid <= product_valid;
                if (product_valid) begin
                    scale_error <= product_error || value < -32768 || value > 32767;
                    scaled <= (product_error || value < -32768 || value > 32767) ? 16'sd0 : value[15:0];
                end
            end
        end
    end
endmodule
