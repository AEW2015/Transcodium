// Bounded 8-bit 4:2:0 inter macroblock reconstruction for four 8x8 luma blocks.
// Coefficients arrive in raster order. They retire as four luma 8x8 blocks,
// four Cb 4x4 blocks and four Cr 4x4 blocks, with row-major pixels in each block.
module avc_uhd_inter_transform8_reconstruct (
    input  logic clk, reset,
    input  logic start_valid,
    output logic start_ready,
    input  logic [511:0] luma_weights,
    input  logic [127:0] cb_weights, cr_weights,
    input  logic signed [5:0] cb_offset, cr_offset,

    input  logic header_valid,
    output logic header_ready,
    input  logic [5:0] qp,
    input  logic coefficient_valid,
    output logic coefficient_ready,
    input  logic [3:0] coefficient_index,
    input  logic [1023:0] coefficient_levels,
    input  logic end_valid, end_error,
    output logic end_ready,

    input  logic prediction_valid,
    output logic prediction_ready,
    input  logic [1:0] prediction_plane,
    input  logic [3:0] prediction_x, prediction_y,
    input  logic [7:0] prediction_pixel,
    input  logic prediction_last, prediction_error,

    output logic out_valid,
    input  logic out_ready,
    output logic [3:0] out_index,
    output logic [511:0] out_pixels,
    output logic out_last, out_error
);
    typedef enum logic [3:0] {
        IDLE, COLLECT, Y_SCALE, Y_TRANSFORM, Y_OUTPUT, CHROMA_START, CHROMA, FAILED
    } phase_t;
    phase_t phase;
    logic prediction_done, entropy_done, have_qp;
    logic collect_failed, coefficient_arrival, unexpected_coefficient, reset_workers;
    logic [5:0] saved_qp;
    logic [511:0] saved_luma_weights;
    logic [127:0] saved_cb_weights, saved_cr_weights;
    logic signed [5:0] saved_cb_offset, saved_cr_offset;
    logic [7:0] prediction_y_pixels[256], prediction_c_pixels[128];
    logic [1023:0] luma_levels[4];
    logic [255:0] chroma_levels[10];
    logic [1023:0] scaled_levels;
    logic [511:0] luma_prediction, luma_pixels;
    logic [127:0] chroma_prediction, chroma_pixels;
    logic [6:0] scale_in;
    logic [5:0] scale_out;
    logic signed [15:0] scaled;
    logic scale_ready, scale_valid, scale_error;
    logic luma_ready, luma_valid;
    logic chroma_start_ready, chroma_in_ready, chroma_valid, chroma_last, chroma_error;
    logic [1:0] luma_index;
    logic [2:0] chroma_out_index;
    logic [3:0] chroma_in_index;
    logic [2:0] chroma_block;
    logic [3:0] next_coefficient;

    localparam logic [131:0] HIGH_CHROMA_QP = {
        6'd39, 6'd39, 6'd39, 6'd39, 6'd38, 6'd38, 6'd38, 6'd37, 6'd37, 6'd37, 6'd36,
        6'd36, 6'd35, 6'd35, 6'd34, 6'd34, 6'd33, 6'd32, 6'd32, 6'd31, 6'd30, 6'd29
    };

    function automatic logic [5:0] chroma_qp(input logic [5:0] qpy, input logic signed [5:0] offset);
        logic signed [7:0] index;
        index = $signed({2'b0, qpy}) + 8'(offset);
        if (index < 0) return 0;
        if (index < 30) return index[5:0];
        if (index >= 51) return 39;
        return HIGH_CHROMA_QP[6 * (int'(index) - 30) +: 6];
    endfunction

    assign start_ready = !reset && phase == IDLE;
    assign header_ready = !reset && phase == COLLECT && !have_qp;
    assign coefficient_ready = !reset && phase == COLLECT && !entropy_done;
    assign end_ready = coefficient_ready;
    assign prediction_ready = !reset && phase == COLLECT && !prediction_done;
    assign out_valid = !reset && ((phase == Y_OUTPUT && luma_valid) || (phase == CHROMA && chroma_valid) || phase == FAILED);
    assign out_index = phase == CHROMA ? 4'd4 + 4'(chroma_out_index) : {2'b0, luma_index};
    assign out_pixels = phase == CHROMA ? {384'b0, chroma_pixels} : phase == FAILED ? '0 : luma_pixels;
    assign out_last = phase == FAILED || (phase == CHROMA && chroma_last);
    assign out_error = phase == FAILED || (phase == CHROMA && chroma_error);
    assign chroma_block = 3'(chroma_in_index - 4'd2);
    assign coefficient_arrival = coefficient_valid && coefficient_ready;
    assign unexpected_coefficient = coefficient_arrival &&
                                    (coefficient_index != next_coefficient || next_coefficient == 14);
    assign reset_workers = reset || phase == FAILED;

    for (genvar row = 0; row < 8; row++) begin : luma_rows
        for (genvar col = 0; col < 8; col++) begin : columns
            assign luma_prediction[8*(row*8+col)+:8] =
                prediction_y_pixels[{luma_index[1], 3'(row), luma_index[0], 3'(col)}];
        end
    end
    for (genvar row = 0; row < 4; row++) begin : chroma_rows
        for (genvar col = 0; col < 4; col++) begin : columns
            assign chroma_prediction[8*(row*4+col)+:8] =
                prediction_c_pixels[{chroma_block[2:1], 2'(row), chroma_block[0], 2'(col)}];
        end
    end

    avc_uhd_inverse_scale luma_scale (
        .clk, .reset(reset_workers), .in_valid(phase == Y_SCALE && !scale_in[6]), .in_ready(scale_ready),
        .size8(1'b1), .dc_prescaled(1'b0), .row(scale_in[5:3]), .column(scale_in[2:0]), .qp(saved_qp),
        .weight(saved_luma_weights[8*scale_in[5:0]+:8]), .level(luma_levels[luma_index][16*scale_in[5:0]+:16]),
        .out_valid(scale_valid), .out_ready(phase == Y_SCALE), .scaled, .scale_error
    );
    avc_uhd_reconstruct_block #(.SIZE(8)) luma (
        .clk, .reset(reset_workers), .in_valid(phase == Y_TRANSFORM), .in_ready(luma_ready), .coefficients(scaled_levels),
        .prediction(luma_prediction), .out_valid(luma_valid), .out_ready(phase == Y_OUTPUT && out_ready),
        .reconstructed(luma_pixels)
    );
    avc_uhd_i16_chroma_reconstruct chroma (
        .clk, .reset(reset_workers), .start_valid(phase == CHROMA_START), .start_ready(chroma_start_ready),
        .cb_qp(chroma_qp(saved_qp, saved_cb_offset)), .cr_qp(chroma_qp(saved_qp, saved_cr_offset)),
        .cb_weights(saved_cb_weights), .cr_weights(saved_cr_weights),
        .in_valid(phase == CHROMA && chroma_in_index < 10), .in_ready(chroma_in_ready),
        .in_error(1'b0), .in_levels(chroma_levels[chroma_in_index]), .prediction(chroma_prediction),
        .out_valid(chroma_valid), .out_ready(phase == CHROMA && out_ready), .out_index(chroma_out_index),
        .pixels(chroma_pixels), .out_last(chroma_last), .out_error(chroma_error)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= IDLE;
        end else case (phase)
            IDLE: if (start_valid) begin
                {prediction_done, entropy_done, have_qp, collect_failed} <= '0;
                next_coefficient <= 0;
                {saved_luma_weights, saved_cb_weights, saved_cr_weights} <= {luma_weights, cb_weights, cr_weights};
                {saved_cb_offset, saved_cr_offset} <= {cb_offset, cr_offset};
                phase <= COLLECT;
            end
            COLLECT: begin
                if (header_valid && header_ready) begin
                    saved_qp <= qp;
                    have_qp <= 1;
                end
                if (coefficient_arrival && !unexpected_coefficient) begin
                    next_coefficient <= next_coefficient + 1'b1;
                    if (coefficient_index < 4)
                        luma_levels[coefficient_index[1:0]] <= coefficient_levels;
                    else
                        chroma_levels[coefficient_index - 4'd4] <= coefficient_levels[255:0];
                end
                if (prediction_valid && prediction_ready) begin
                    if (prediction_plane == 0)
                        prediction_y_pixels[{prediction_y, prediction_x}] <= prediction_pixel;
                    else
                        prediction_c_pixels[{prediction_plane[1], prediction_y[2:0], prediction_x[2:0]}] <= prediction_pixel;
                    prediction_done <= prediction_last || prediction_error;
                end
                if (end_valid && end_ready) entropy_done <= 1;
                if (unexpected_coefficient || (end_valid && end_ready && (end_error || !have_qp ||
                    (next_coefficient != 14 && !(next_coefficient == 13 && coefficient_arrival)))) ||
                    (prediction_valid && prediction_ready && prediction_error)) collect_failed <= 1;
                if (prediction_done && entropy_done) begin
                    luma_index <= 0;
                    scale_in <= 0;
                    scale_out <= 0;
                    phase <= collect_failed ? FAILED : Y_SCALE;
                end
            end
            Y_SCALE: begin
                if (!scale_in[6] && scale_ready) scale_in <= scale_in + 1'b1;
                if (scale_valid) begin
                    scaled_levels[16*scale_out+:16] <= scaled;
                    scale_out <= scale_out + 1'b1;
                    if (scale_error) phase <= FAILED;
                    else if (scale_out == 63) phase <= Y_TRANSFORM;
                end
            end
            Y_TRANSFORM: if (luma_ready) phase <= Y_OUTPUT;
            Y_OUTPUT: if (out_valid && out_ready) begin
                luma_index <= luma_index + 1'b1;
                scale_in <= 0;
                scale_out <= 0;
                phase <= luma_index == 3 ? CHROMA_START : Y_SCALE;
            end
            CHROMA_START: if (chroma_start_ready) begin
                chroma_in_index <= 0;
                phase <= CHROMA;
            end
            CHROMA: begin
                if (chroma_in_ready && chroma_in_index < 10) chroma_in_index <= chroma_in_index + 1'b1;
                if (out_valid && out_ready && out_last) phase <= IDLE;
            end
            FAILED: if (out_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
