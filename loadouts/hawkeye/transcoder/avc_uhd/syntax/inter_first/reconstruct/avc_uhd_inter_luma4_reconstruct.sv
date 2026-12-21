// Inverse-scale all sixteen coefficients of one inter luma block, then
// inverse-transform and add the corresponding 4x4 motion predictor.
module avc_uhd_inter_luma4_reconstruct (
    input  logic clk, reset,
    input  logic in_valid,
    output logic in_ready,
    input  logic [5:0] qp,
    input  logic [127:0] weights, prediction,
    input  logic [255:0] levels,
    output logic out_valid,
    input  logic out_ready,
    output logic [127:0] pixels,
    output logic out_error
);
    typedef enum logic [2:0] {IDLE, SCALE, TRANSFORM, OUTPUT, FAILED} phase_t;
    phase_t phase;
    logic [5:0] saved_qp;
    logic [127:0] saved_weights, saved_prediction, reconstructed;
    logic [255:0] saved_levels, scaled_levels;
    logic [4:0] sent;
    logic [3:0] received;
    logic scale_in_ready, scale_out_valid, scale_error, transform_in_ready, transform_out_valid;
    logic signed [15:0] scaled;

    assign in_ready = !reset && phase == IDLE;
    assign out_valid = !reset && ((phase == OUTPUT && transform_out_valid) || phase == FAILED);
    assign out_error = out_valid && phase == FAILED;
    assign pixels = phase == FAILED ? '0 : reconstructed;

    avc_uhd_inverse_scale scale (
        .clk, .reset(reset || phase == FAILED), .in_valid(phase == SCALE && !sent[4]), .in_ready(scale_in_ready),
        .size8(1'b0), .dc_prescaled(1'b0), .row({1'b0, sent[3:2]}), .column({1'b0, sent[1:0]}),
        .qp(saved_qp), .weight(saved_weights[8*sent[3:0]+:8]), .level(saved_levels[16*sent[3:0]+:16]),
        .out_valid(scale_out_valid), .out_ready(phase == SCALE), .scaled, .scale_error
    );

    avc_uhd_reconstruct_block #(.SIZE(4)) inverse (
        .clk, .reset, .in_valid(phase == TRANSFORM), .in_ready(transform_in_ready),
        .coefficients(scaled_levels), .prediction(saved_prediction), .out_valid(transform_out_valid),
        .out_ready(phase == OUTPUT && out_ready), .reconstructed
    );

    always_ff @(posedge clk) begin
        if (reset) phase <= IDLE;
        else case (phase)
            IDLE: if (in_valid) begin
                {saved_qp, saved_weights, saved_prediction, saved_levels} <= {qp, weights, prediction, levels};
                sent <= '0;
                received <= '0;
                phase <= SCALE;
            end
            SCALE: begin
                if (!sent[4] && scale_in_ready) sent <= sent + 1'b1;
                if (scale_out_valid) begin
                    scaled_levels[16*received+:16] <= scaled;
                    received <= received + 1'b1;
                    if (scale_error) phase <= FAILED;
                    else if (received == 15) phase <= TRANSFORM;
                end
            end
            TRANSFORM: if (transform_in_ready) phase <= OUTPUT;
            OUTPUT, FAILED: if (out_valid && out_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
