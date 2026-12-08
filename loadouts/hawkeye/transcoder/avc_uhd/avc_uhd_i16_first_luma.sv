// Reconstruct the upper-left luma block of an Intra16 DC macroblock at a slice boundary.
module avc_uhd_i16_first_luma (
    input  logic clk, reset,
    input  logic in_valid,
    output logic in_ready,
    input  logic [5:0] qp,
    input  logic [127:0] weights,
    input  logic [255:0] dc_levels, ac_levels,
    output logic out_valid,
    input  logic out_ready,
    output logic [127:0] pixels,
    output logic out_error
);
    typedef enum logic [2:0] {IDLE, DC, SCALE, RECONSTRUCT, OUTPUT_PIXELS} phase_t;
    phase_t phase;
    logic dc_ready, dc_valid, dc_error;
    logic signed [15:0] dc_value;
    logic [3:0] dc_index;
    logic dc_last;
    logic [5:0] saved_qp;
    logic [127:0] saved_weights;
    logic [255:0] levels, coefficients;
    logic [4:0] scale_input;
    logic [3:0] scale_output;
    logic scale_ready, scale_valid, scale_error, all_errors;
    logic signed [15:0] scaled;
    logic recon_ready, recon_valid;

    assign in_ready = phase == IDLE && dc_ready;
    assign out_valid = phase == OUTPUT_PIXELS && recon_valid && !reset;
    assign out_error = all_errors;

    avc_uhd_dc_transform dc (
        .clk, .reset, .in_valid(in_valid && phase == IDLE), .in_ready(dc_ready), .chroma(1'b0),
        .qp, .weight(weights[7:0]), .levels(dc_levels), .out_valid(dc_valid), .out_ready(1'b1),
        .out_index(dc_index), .out_dc(dc_value), .out_last(dc_last), .out_error(dc_error)
    );
    avc_uhd_inverse_scale scale (
        .clk, .reset, .in_valid(phase == SCALE && !scale_input[4]), .in_ready(scale_ready),
        .size8(1'b0), .dc_prescaled(scale_input == 0), .row({1'b0, scale_input[3:2]}),
        .column({1'b0, scale_input[1:0]}), .qp(saved_qp), .weight(saved_weights[8*scale_input[3:0]+:8]),
        .level(levels[16*scale_input[3:0]+:16]), .out_valid(scale_valid), .out_ready(phase == SCALE),
        .scaled, .scale_error
    );
    avc_uhd_reconstruct_block #(.SIZE(4)) reconstruct (
        .clk, .reset, .in_valid(phase == RECONSTRUCT), .in_ready(recon_ready), .coefficients,
        .prediction({16{8'd128}}), .out_valid(recon_valid),
        .out_ready(phase == OUTPUT_PIXELS && out_ready), .reconstructed(pixels)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= IDLE;
        end else begin
            case (phase)
                IDLE: if (in_valid && in_ready) begin
                    saved_weights <= weights;
                    saved_qp <= qp;
                    levels <= ac_levels;
                    phase <= DC;
                end
                DC: if (dc_valid && dc_index == 0 && !dc_last) begin
                    levels[15:0] <= dc_value;
                    all_errors <= dc_error;
                    scale_input <= 0;
                    scale_output <= 0;
                    phase <= SCALE;
                end
                SCALE: begin
                    if (!scale_input[4] && scale_ready) scale_input <= scale_input + 1'b1;
                    if (scale_valid) begin
                        coefficients[16*scale_output+:16] <= scaled;
                        all_errors <= all_errors || scale_error;
                        scale_output <= scale_output + 1'b1;
                        if (scale_output == 15) phase <= RECONSTRUCT;
                    end
                end
                RECONSTRUCT: if (recon_ready) phase <= OUTPUT_PIXELS;
                OUTPUT_PIXELS: if (out_valid && out_ready) phase <= IDLE;
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
