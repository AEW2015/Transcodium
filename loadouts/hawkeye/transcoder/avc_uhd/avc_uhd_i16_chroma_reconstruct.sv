// Intra 4:2:0 chroma pixels from both DC vectors followed by eight AC blocks.
module avc_uhd_i16_chroma_reconstruct (
    input  logic clk, reset,
    input  logic start_valid,
    output logic start_ready,
    input  logic [5:0] cb_qp, cr_qp,
    input  logic [127:0] cb_weights, cr_weights,

    input  logic in_valid,
    output logic in_ready,
    input  logic in_error,
    input  logic [255:0] in_levels,
    input  logic [127:0] prediction,

    output logic out_valid,
    input  logic out_ready,
    output logic [2:0] out_index,
    output logic [127:0] pixels,
    output logic out_last, out_error
);
    typedef enum logic [2:0] {IDLE, INPUT_BLOCK, DC, SCALE, RECONSTRUCT, OUTPUT_PIXELS} phase_t;
    phase_t phase;
    logic dc_ready, dc_valid, dc_error, dc_last;
    logic signed [15:0] dc_value;
    logic [3:0] dc_index, index;
    logic signed [15:0] dc_values[8];
    logic is_dc, plane, failed;
    logic [5:0] saved_cb_qp, saved_cr_qp, active_qp;
    logic [127:0] saved_cb_weights, saved_cr_weights, active_weights, saved_prediction;
    logic [255:0] levels, coefficients;
    logic [4:0] scale_input;
    logic [3:0] scale_output;
    logic scale_ready, scale_valid, scale_error;
    logic signed [15:0] scaled;
    logic recon_ready, recon_valid;
    logic [127:0] reconstructed;

    assign start_ready = !reset && phase == IDLE;
    assign in_ready = !reset && phase == INPUT_BLOCK && (!is_dc || dc_ready || in_error);
    assign out_valid = !reset && phase == OUTPUT_PIXELS && (recon_valid || failed);
    assign is_dc = index < 4'd2;
    assign out_index = is_dc ? 3'd0 : 3'(index - 4'd2);
    assign out_last = out_index == 3'd7 || failed;
    assign out_error = failed;
    assign pixels = failed ? '0 : reconstructed;
    assign plane = is_dc ? index[0] : out_index[2];
    assign active_qp = plane ? saved_cr_qp : saved_cb_qp;
    assign active_weights = plane ? saved_cr_weights : saved_cb_weights;

    avc_uhd_dc_transform dc (
        .clk, .reset, .in_valid(in_valid && phase == INPUT_BLOCK && is_dc && !in_error), .in_ready(dc_ready), .chroma(1'b1),
        .qp(active_qp), .weight(active_weights[7:0]), .levels(in_levels), .out_valid(dc_valid), .out_ready(phase == DC),
        .out_index(dc_index), .out_dc(dc_value), .out_last(dc_last), .out_error(dc_error)
    );
    avc_uhd_inverse_scale scale (
        .clk, .reset, .in_valid(phase == SCALE && !scale_input[4]), .in_ready(scale_ready),
        .size8(1'b0), .dc_prescaled(scale_input == 0), .row({1'b0, scale_input[3:2]}),
        .column({1'b0, scale_input[1:0]}), .qp(active_qp), .weight(active_weights[8*scale_input[3:0]+:8]),
        .level(levels[16*scale_input[3:0]+:16]), .out_valid(scale_valid), .out_ready(phase == SCALE),
        .scaled, .scale_error
    );
    avc_uhd_reconstruct_block #(.SIZE(4)) reconstruct (
        .clk, .reset, .in_valid(phase == RECONSTRUCT), .in_ready(recon_ready), .coefficients,
        .prediction(saved_prediction), .out_valid(recon_valid),
        .out_ready(phase == OUTPUT_PIXELS && out_ready), .reconstructed
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= IDLE;
        end else begin
            case (phase)
                IDLE: if (start_valid) begin
                    {saved_cb_qp, saved_cr_qp} <= {cb_qp, cr_qp};
                    {saved_cb_weights, saved_cr_weights} <= {cb_weights, cr_weights};
                    index <= 0;
                    failed <= 0;
                    phase <= INPUT_BLOCK;
                end
                INPUT_BLOCK: if (in_valid && in_ready) begin
                    if (in_error) begin
                        failed <= 1;
                        phase <= OUTPUT_PIXELS;
                    end else if (is_dc) begin
                        phase <= DC;
                    end else begin
                        levels <= {in_levels[255:16], dc_values[out_index]};
                        saved_prediction <= prediction;
                        scale_input <= 0;
                        scale_output <= 0;
                        phase <= SCALE;
                    end
                end
                DC: if (dc_valid) begin
                    dc_values[{plane, dc_index[1:0]}] <= dc_value;
                    failed <= failed || dc_error || dc_index[3:2] != 0;
                    if (dc_last) begin
                        index <= index + 4'd1;
                        phase <= failed || dc_error || dc_index[3:2] != 0 ? OUTPUT_PIXELS : INPUT_BLOCK;
                    end
                end
                SCALE: begin
                    if (!scale_input[4] && scale_ready) scale_input <= scale_input + 1'b1;
                    if (scale_valid) begin
                        coefficients[16*scale_output+:16] <= scaled;
                        failed <= failed || scale_error;
                        scale_output <= scale_output + 1'b1;
                        if (scale_output == 15) phase <= failed || scale_error ? OUTPUT_PIXELS : RECONSTRUCT;
                    end
                end
                RECONSTRUCT: if (recon_ready) phase <= OUTPUT_PIXELS;
                OUTPUT_PIXELS: if (out_valid && out_ready) begin
                    if (out_last) phase <= IDLE;
                    else begin
                        index <= index + 4'd1;
                        phase <= INPUT_BLOCK;
                    end
                end
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
