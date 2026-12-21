// Assemble one decoded H.264 Intra_8x8 luma block from its mode and levels.
// Coefficients are inverse-scanned and scaled before acceptance.
module avc_uhd_intra8_reconstruct (
    input  logic          clk, reset,
    input  logic          in_valid,
    output logic          in_ready,
    input  logic [3:0]    mode,
    input  logic          top_available, top_right_available, left_available, corner_available,
    input  logic [127:0]  top_edge,
    input  logic [63:0]   left_edge,
    input  logic [7:0]    corner,
    input  logic [1023:0] coefficients,
    output logic          out_valid,
    input  logic          out_ready,
    output logic [511:0]  pixels,
    output logic          out_error
);
    typedef enum logic [2:0] {IDLE, PREDICT, SUBMIT, COMPLETE, INVALID} phase_t;
    phase_t phase;
    logic [1023:0] saved_coefficients;
    logic [511:0] prediction, reconstructed;
    logic predict_ready, row_valid, row_last, row_error;
    logic [2:0] row_index;
    logic [63:0] row_data;
    logic transform_ready, transform_valid;

    assign in_ready = predict_ready && phase == IDLE;
    assign out_error = phase == INVALID;
    assign out_valid = !reset && (out_error || (phase == COMPLETE && transform_valid));
    assign pixels = out_error ? '0 : reconstructed;

    avc_uhd_intra8_predict predictor (
        .clk, .reset, .in_valid(in_valid && phase == IDLE), .in_ready(predict_ready),
        .mode, .top_available, .top_right_available, .left_available, .corner_available,
        .top_edge, .left_edge, .corner,
        .out_valid(row_valid), .out_ready(phase == PREDICT), .pixels(row_data),
        .row_index, .out_last(row_last), .out_error(row_error)
    );

    avc_uhd_reconstruct_block #(.SIZE(8)) residual (
        .clk, .reset, .in_valid(phase == SUBMIT), .in_ready(transform_ready),
        .coefficients(saved_coefficients), .prediction,
        .out_valid(transform_valid), .out_ready(phase == COMPLETE && out_ready), .reconstructed
    );

    always_ff @(posedge clk) begin
        if (reset) phase <= IDLE;
        else begin
            case (phase)
                IDLE: if (in_valid && in_ready) begin
                    saved_coefficients <= coefficients;
                    phase <= PREDICT;
                end
                PREDICT: if (row_valid) begin
                    prediction[row_index*64+:64] <= row_data;
                    if (row_last) phase <= row_error ? INVALID : SUBMIT;
                end
                SUBMIT: if (transform_ready) phase <= COMPLETE;
                COMPLETE, INVALID: if (out_valid && out_ready) phase <= IDLE;
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
