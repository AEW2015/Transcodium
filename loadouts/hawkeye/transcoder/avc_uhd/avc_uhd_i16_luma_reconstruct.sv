// Intra16 luma reconstruction. AC and prediction blocks follow H.264 block order.
module avc_uhd_i16_luma_reconstruct (
    input  logic clk, reset,
    input  logic start_valid,
    output logic start_ready,
    input  logic [5:0] qp,
    input  logic [127:0] weights,
    input  logic [255:0] dc_levels,

    input  logic ac_valid,
    output logic ac_ready,
    input  logic ac_error,
    input  logic [255:16] ac_levels,
    input  logic [127:0] prediction,

    output logic out_valid,
    input  logic out_ready,
    output logic [3:0] out_index,
    output logic [127:0] pixels,
    output logic out_last, out_error
);
    typedef enum logic [2:0] {IDLE, DC, AC, SCALE, RECONSTRUCT, OUTPUT_PIXELS} phase_t;
    phase_t phase;
    logic dc_ready, dc_valid, dc_error, dc_last;
    logic signed [15:0] dc_value;
    logic [3:0] dc_index, dc_raster_index;
    logic dc_failed, block_failed;
    logic signed [15:0] dc_scaled[16];
    logic [5:0] saved_qp;
    logic [127:0] saved_weights, saved_prediction;
    logic [255:0] levels, coefficients;
    logic [4:0] scale_input;
    logic [3:0] scale_output;
    logic scale_ready, scale_valid, scale_error;
    logic signed [15:0] scaled;
    logic recon_ready, recon_valid;
    logic [127:0] reconstructed;

    assign start_ready = !reset && phase == IDLE && dc_ready;
    assign ac_ready = !reset && phase == AC;
    assign out_valid = !reset && phase == OUTPUT_PIXELS && (recon_valid || block_failed);
    assign out_error = block_failed;
    assign out_last = out_index == 4'd15 || block_failed;
    assign pixels = block_failed ? '0 : reconstructed;
    assign dc_raster_index = {out_index[3], out_index[1], out_index[2], out_index[0]};

    avc_uhd_dc_transform dc (
        .clk, .reset, .in_valid(start_valid && phase == IDLE), .in_ready(dc_ready), .chroma(1'b0),
        .qp, .weight(weights[7:0]), .levels(dc_levels), .out_valid(dc_valid), .out_ready(phase == DC),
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
        .prediction(saved_prediction), .out_valid(recon_valid),
        .out_ready(phase == OUTPUT_PIXELS && out_ready), .reconstructed
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= IDLE;
        end else begin
            case (phase)
                IDLE: if (start_valid && start_ready) begin
                    saved_weights <= weights;
                    saved_qp <= qp;
                    out_index <= 0;
                    dc_failed <= 0;
                    block_failed <= 0;
                    phase <= DC;
                end
                DC: if (dc_valid) begin
                    dc_scaled[dc_index] <= dc_value;
                    dc_failed <= dc_failed || dc_error;
                    if (dc_last) begin
                        block_failed <= dc_failed || dc_error;
                        phase <= dc_failed || dc_error ? OUTPUT_PIXELS : AC;
                    end
                end
                AC: if (ac_valid) begin
                    levels <= {ac_levels, dc_scaled[dc_raster_index]};
                    saved_prediction <= prediction;
                    scale_input <= 0;
                    scale_output <= 0;
                    block_failed <= ac_error;
                    phase <= ac_error ? OUTPUT_PIXELS : SCALE;
                end
                SCALE: begin
                    if (!scale_input[4] && scale_ready) scale_input <= scale_input + 1'b1;
                    if (scale_valid) begin
                        coefficients[16*scale_output+:16] <= scaled;
                        block_failed <= block_failed || scale_error;
                        scale_output <= scale_output + 1'b1;
                        if (scale_output == 15)
                            phase <= block_failed || scale_error ? OUTPUT_PIXELS : RECONSTRUCT;
                    end
                end
                RECONSTRUCT: if (recon_ready) phase <= OUTPUT_PIXELS;
                OUTPUT_PIXELS: if (out_valid && out_ready) begin
                    if (out_last) phase <= IDLE;
                    else begin
                        out_index <= out_index + 4'd1;
                        phase <= AC;
                    end
                end
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
