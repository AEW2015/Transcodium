// Select the horizontal DCT basis at AV1 scan position 1 of a 64x64 block.
// Every row has the same prediction for this bounded DC + AC profile. Column
// sums are sufficient for exact SSE comparison, since sum(source^2) is shared.
module p4v2_av1_luma_ac64 #(
    parameter int VISIBLE_ROWS = 64,
    parameter bit LOAD_TOTALS = 0
) (
    input logic clk, rst,
    input logic sample_valid, first_row,
    input logic [5:0] sample_x,
    input logic [7:0] sample_data,
    input logic [13:0] sample_total,
    input logic start,
    input logic signed [12:0] dc_level,
    input logic [7:0] predictor,
    output logic valid,
    output logic [2:0] selection,
    input logic [5:0] query_x,
    output logic [7:0] reconstructed
);
    // Positive half of the first row pass of the 64-point integer IDCT at
    // qindex 60. The AC dequantizer is 67 and the 64x64 scale shift is 2.
    // Both the other spatial half and a negative coefficient change the sign.
    localparam logic [12:0] BASIS_128 [0:31] = '{
        2143,2138,2127,2112,2091,2066,2035,2000,1959,1915,1864,1811,1752,1690,1623,1553,
        1478,1401,1318,1234,1146,1057,963,869,771,673,571,470,366,263,157,53
    };
    localparam logic [12:0] BASIS_384 [0:31] = '{
        6430,6414,6382,6337,6274,6198,6106,6001,5878,5745,5593,5433,5257,5070,4868,4659,
        4434,4202,3954,3704,3439,3171,2890,2608,2313,2019,1713,1410,1098,789,471,159
    };
    // Candidate order breaks exact ties in favor of smaller coefficients.
    // 0, +128, -128, +384, -384.
    function automatic logic signed [13:0] horizontal_basis(
        input logic [2:0] candidate, input logic [5:0] x
    );
        logic [4:0] index;
        logic signed [13:0] positive;
        index = x[5] ? ~x[4:0] : x[4:0];
        positive = candidate==0 ? 14'sd0 : candidate>2 ?
                   $signed({1'b0,BASIS_384[index]}) : $signed({1'b0,BASIS_128[index]});
        return (candidate==2 || candidate==4) ^ x[5] ? -positive : positive;
    endfunction

    typedef enum logic [2:0] {
        IDLE, ABS_LEVEL, DEQUANT_PRODUCT, DEQUANT_SIGN, DC_PRODUCT, DC_ROUND, ISSUE, DRAIN
    } state_t;
    state_t state;
    logic [13:0] column_sum[0:63];
    logic [7:0] candidate_pixels[0:319];
    logic signed [12:0] input_level;
    logic [12:0] dc_magnitude;
    logic dc_negative;
    logic [18:0] dequant_product;
    logic signed [17:0] dequantized;
    logic signed [30:0] dc_product;
    logic signed [15:0] held_dc_row;
    logic [7:0] held_predictor;

    logic [5:0] column;
    logic [2:0] candidate;
    logic [8:0] valid_pipe;
    logic [8:0] position[0:8];
    logic [13:0] source_sum[0:5];
    logic signed [13:0] basis;
    logic signed [15:0] mixed;
    logic signed [28:0] inverse_product;
    logic signed [10:0] inverse_delta, raw_pixel;
    logic [7:0] clipped, pixel_for_difference, pixel_for_product;
    logic [14:0] scaled_pixel, twice_sum;
    logic signed [15:0] difference;
    logic signed [24:0] term;
    logic signed [31:0] score, best_score, completed_score;
    logic [2:0] completed_candidate;
    logic completed_valid;

    // Capture the exact pixels evaluated by the metric. Once valid asserts,
    // reading a reconstructed column needs only its winning candidate/address.
    assign reconstructed = candidate_pixels[{selection,query_x}];

    always_ff @(posedge clk) begin
        if(sample_valid) begin
            if(LOAD_TOTALS) column_sum[sample_x] <= sample_total;
            else if(first_row) column_sum[sample_x] <= 14'(sample_data);
            else column_sum[sample_x] <= column_sum[sample_x]+14'(sample_data);
        end
        if(valid_pipe[5])
            candidate_pixels[position[5]] <= clipped;

        // Keep each column's original statistic aligned with its candidate
        // through the separable IDCT and clipping pipeline.
        position[0] <= {candidate,column};
        for(int i=1; i<9; i++) position[i] <= position[i-1];
        source_sum[0] <= column_sum[column];
        for(int i=1; i<6; i++) source_sum[i] <= source_sum[i-1];

        basis <= horizontal_basis(candidate,column);
        mixed <= 16'((18'(held_dc_row) + 18'(basis) + 18'sd2) >>> 2);
        inverse_product <= mixed * 13'sd2896;
        // floor((floor((v+2048)/4096)+8)/16) = floor((v+34816)/65536).
        inverse_delta <= 11'((inverse_product + 29'sd34816) >>> 16);
        raw_pixel <= inverse_delta + $signed({3'b0,held_predictor});
        clipped <= raw_pixel<0 ? 8'd0 : raw_pixel>255 ? 8'd255 : 8'(raw_pixel);
        scaled_pixel <= 15'(VISIBLE_ROWS) * 15'(clipped);
        twice_sum <= {source_sum[5],1'b0};
        pixel_for_difference <= clipped;
        difference <= $signed({1'b0,scaled_pixel}) - $signed({1'b0,twice_sum});
        pixel_for_product <= pixel_for_difference;
        term <= $signed({1'b0,pixel_for_product}) * difference;
    end

    always_ff @(posedge clk) begin
        if(rst) begin
            state <= IDLE;
            valid <= 0;
            valid_pipe <= 0;
            completed_valid <= 0;
            selection <= 0;
            column <= 0;
            candidate <= 0;
        end else if(start) begin
            state <= ABS_LEVEL;
            input_level <= dc_level;
            held_predictor <= predictor;
            valid <= 0;
            valid_pipe <= 0;
            completed_valid <= 0;
            selection <= 0;
            column <= 0;
            candidate <= 0;
        end else begin
            valid_pipe <= {valid_pipe[7:0],state==ISSUE};
            completed_valid <= valid_pipe[8] && position[8][5:0]==63;
            case(state)
                ABS_LEVEL: begin
                    dc_magnitude <= 13'(input_level[12] ? -input_level : input_level);
                    dc_negative <= input_level[12];
                    state <= DEQUANT_PRODUCT;
                end
                DEQUANT_PRODUCT: begin
                    dequant_product <= dc_magnitude * 6'd57;
                    state <= DEQUANT_SIGN;
                end
                DEQUANT_SIGN: begin
                    dequantized <= dc_negative ? -$signed({1'b0,dequant_product[18:2]}) :
                                                 $signed({1'b0,dequant_product[18:2]});
                    state <= DC_PRODUCT;
                end
                DC_PRODUCT: begin
                    dc_product <= dequantized * 13'sd2896;
                    state <= DC_ROUND;
                end
                DC_ROUND: begin
                    held_dc_row <= 16'((dc_product+31'sd2048) >>> 12);
                    state <= ISSUE;
                end
                ISSUE: begin
                    column <= column+1'b1;
                    if(column==63) begin
                        if(candidate==4) state <= DRAIN;
                        else candidate <= candidate+1'b1;
                    end
                end
                default: ;
            endcase
            if(valid_pipe[8]) begin
                if(position[8][5:0]==0) score <= 32'(term);
                else score <= score+32'(term);
                if(position[8][5:0]==63) begin
                    completed_score <= score+32'(term);
                    completed_candidate <= position[8][8:6];
                end
            end
            if(completed_valid) begin
                if(completed_candidate==0 || completed_score<best_score) begin
                    best_score <= completed_score;
                    selection <= completed_candidate;
                end
                if(completed_candidate==4) begin
                    valid <= 1;
                    state <= IDLE;
                end
            end
        end
    end
endmodule
