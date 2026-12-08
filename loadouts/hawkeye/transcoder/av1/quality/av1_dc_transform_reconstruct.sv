// One tile-local DC_PRED block at a time. The caller routes reconstructed borders.
module av1_dc_transform_reconstruct #(
    parameter int SIZE = 32,
    parameter bit EXPORT_COEFFICIENTS = 1'b0
) (
    input  logic              clk, rst,
    input  logic              border_valid,
    output logic              border_ready,
    input  logic [8*SIZE-1:0]  top_border, left_border,
    input  logic              top_available, left_available, tile_top, tile_left,
    input  logic              pixel_valid,
    output logic              pixel_ready,
    input  logic [31:0]       samples,
    input  logic [7:0]        dc_qindex, ac_qindex,
    input  logic [5:0]        frequency_count,
    output logic              block_active,
    output logic [7:0]        prediction_dc,
    output logic              recon_valid,
    input  logic              recon_ready,
    output logic [4:0]        recon_x, recon_y,
    output logic [31:0]       recon_pixels,
    output logic              recon_last,
    output logic [3:0]        accepted_nonzero,
    output logic              quantized_valid,
    input  logic              quantized_ready,
    output logic [4:0]        quantized_x, quantized_y,
    output logic              quantized_last,
    output logic signed [20:0] quantized_level [0:3]
);
    typedef enum logic [1:0] {BORDERS, DC_RESULT, RECONSTRUCT} phase_t;
    phase_t phase;
    logic req_ready, dc_valid, sample_ready, unused_prediction_ready;
    logic [7:0] dc;
    logic [31:0] prediction;

    assign border_ready = !rst && phase == BORDERS && req_ready;
    assign block_active = !rst && phase == RECONSTRUCT;
    assign pixel_ready = block_active && sample_ready;
    assign prediction = {4{prediction_dc}};

    av1_dc_predict_square #(.SIZE(SIZE)) predictor (
        .clk, .rst, .req_valid(border_valid && phase == BORDERS), .req_ready,
        .top_border, .left_border, .top_available, .left_available, .tile_top, .tile_left,
        .dc_valid, .dc_ready(phase == DC_RESULT), .dc_value(dc)
    );
    av1_transform_reconstruct #(.SIZE(SIZE), .EXPORT_COEFFICIENTS(EXPORT_COEFFICIENTS)) transform (
        .clk, .rst, .pixel_valid(pixel_valid && block_active), .pixel_ready(sample_ready), .samples,
        .predictors(prediction), .dc_qindex, .ac_qindex, .frequency_count, .prediction_valid(block_active),
        .prediction_ready(unused_prediction_ready), .prediction,
        .recon_valid, .recon_ready, .recon_x, .recon_y, .recon_pixels, .recon_last, .accepted_nonzero,
        .quantized_valid, .quantized_ready, .quantized_x, .quantized_y, .quantized_last, .quantized_level
    );

    always_ff @(posedge clk) begin
        if (rst) begin
            phase <= BORDERS;
            prediction_dc <= 8'd128;
        end else case (phase)
            BORDERS: if (border_valid && border_ready) phase <= DC_RESULT;
            DC_RESULT: if (dc_valid) begin
                prediction_dc <= dc;
                phase <= RECONSTRUCT;
            end
            RECONSTRUCT: if (recon_valid && recon_ready && recon_last) phase <= BORDERS;
            default: phase <= BORDERS;
        endcase
    end
endmodule
