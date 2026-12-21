// Reconstruct four causal luma blocks and two prediction-only chroma planes.
module avc_uhd_p_intra8_reconstruct (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic [63:0] luma_modes,
    input logic [1:0] chroma_mode, chroma_pattern,
    input logic [5:0] qp,
    input logic [511:0] weights,
    input logic coefficient_valid,
    input logic [3:0] coefficient_index,
    input logic [1023:0] coefficient_levels,
    input logic end_valid, end_error,

    input logic above_available, west_available, above_right_available,
    input logic [127:0] above_luma, west_luma,
    input logic [63:0] above_right_luma, above_cb, above_cr, west_cb, west_cr,
    input logic [7:0] corner_luma, corner_cb, corner_cr,

    output logic out_valid,
    input logic out_ready,
    output logic [2:0] out_index,
    output logic [511:0] out_pixels,
    output logic out_error
);
    typedef enum logic [3:0] {IDLE, COLLECT, Y_SCALE, Y_START, Y_OUTPUT, CHROMA_START, CHROMA_ROWS,
                              CHROMA_OUTPUT, FAILED} phase_t;
    phase_t phase;
    logic [63:0] saved_modes;
    logic [1:0] saved_chroma_mode;
    logic [5:0] saved_qp;
    logic [511:0] saved_weights;
    logic [1023:0] levels[4], scaled_levels;
    logic [3:0] luma_received;
    logic [1:0] luma_index;
    logic chroma_plane, chroma_failed;
    logic [511:0] reconstructed, chroma_pixels;
    logic [127:0] internal_above, internal_west, top_edge;
    logic [63:0] left_edge, chroma_row;
    logic [7:0] internal_corner, corner;
    logic top_samples, top_right_samples, left_samples, corner_samples;
    logic scale_ready, scale_valid, scale_error, y_ready, y_valid, y_error;
    logic chroma_ready, chroma_valid, chroma_last, chroma_error;
    logic [6:0] scale_input;
    logic [5:0] scale_output;
    logic [2:0] chroma_row_index;
    logic signed [15:0] scaled_coefficient;

    assign start_ready = !reset && phase == IDLE;
    assign out_valid = phase == FAILED || (phase == Y_OUTPUT && y_valid) || phase == CHROMA_OUTPUT;
    assign out_error = phase == FAILED || (phase == Y_OUTPUT && y_error);
    assign out_index = phase == CHROMA_OUTPUT ? {2'b10, chroma_plane} : {1'b0, luma_index};
    assign out_pixels = phase == CHROMA_OUTPUT ? chroma_pixels : reconstructed;

    avc_uhd_intra8_block_edges luma_edges (
        .block_index(luma_index), .above_available, .above_right_available,
        .above_left_available(above_available && west_available), .west_available,
        .above(above_luma), .west(west_luma), .above_right(above_right_luma), .above_left(corner_luma),
        .internal_above, .internal_west, .internal_corner,
        .top_available(top_samples), .top_right_available(top_right_samples),
        .left_available(left_samples), .corner_available(corner_samples), .top_edge, .left_edge, .corner
    );

    avc_uhd_inverse_scale scale (
        .clk, .reset, .in_valid(phase == Y_SCALE && !scale_input[6]), .in_ready(scale_ready),
        .size8(1'b1), .dc_prescaled(1'b0), .row(scale_input[5:3]), .column(scale_input[2:0]), .qp(saved_qp),
        .weight(saved_weights[8*scale_input[5:0]+:8]), .level(levels[luma_index][16*scale_input[5:0]+:16]),
        .out_valid(scale_valid), .out_ready(phase == Y_SCALE), .scaled(scaled_coefficient), .scale_error
    );

    avc_uhd_intra8_reconstruct luma (
        .clk, .reset, .in_valid(phase == Y_START), .in_ready(y_ready),
        .mode(saved_modes[16 * int'(luma_index[1]) * 2 + 8 * int'(luma_index[0])+:4]),
        .top_available(top_samples), .top_right_available(top_right_samples),
        .left_available(left_samples), .corner_available(corner_samples), .top_edge, .left_edge, .corner,
        .coefficients(scaled_levels), .out_valid(y_valid), .out_ready(phase == Y_OUTPUT && out_ready),
        .pixels(reconstructed), .out_error(y_error)
    );

    avc_uhd_chroma_intra_predict chroma (
        .clk, .reset, .in_valid(phase == CHROMA_START), .in_ready(chroma_ready), .mode(saved_chroma_mode),
        .top_available({2{above_available}}), .left_available({2{west_available}}),
        .corner_available(above_available && west_available), .top_edge(chroma_plane ? above_cr : above_cb),
        .left_edge(chroma_plane ? west_cr : west_cb), .corner(chroma_plane ? corner_cr : corner_cb),
        .out_valid(chroma_valid), .out_ready(phase == CHROMA_ROWS), .pixels(chroma_row),
        .row_index(chroma_row_index), .out_last(chroma_last), .out_error(chroma_error)
    );

    always_ff @(posedge clk) begin
        if (reset) phase <= IDLE;
        else begin
            case (phase)
                IDLE: if (start_valid) begin
                    {saved_modes, saved_chroma_mode, saved_qp, saved_weights} <= {luma_modes, chroma_mode, qp, weights};
                    luma_received <= '0;
                    chroma_failed <= chroma_pattern != 0;
                    phase <= COLLECT;
                end
                COLLECT: begin
                    if (coefficient_valid && coefficient_index < 4) begin
                        levels[coefficient_index[1:0]] <= coefficient_levels;
                        luma_received[coefficient_index[1:0]] <= 1;
                    end
                    if (end_valid) begin
                        {luma_index, chroma_plane, scale_input, scale_output} <= '0;
                        phase <= (end_error || chroma_failed || luma_received != 4'b1111) ? FAILED : Y_SCALE;
                    end
                end
                Y_SCALE: begin
                    if (!scale_input[6] && scale_ready) scale_input <= scale_input + 1'b1;
                    if (scale_valid) begin
                        scaled_levels[16*scale_output+:16] <= scaled_coefficient;
                        scale_output <= scale_output + 1'b1;
                        if (scale_error) phase <= FAILED;
                        else if (scale_output == 63) phase <= Y_START;
                    end
                end
                Y_START: if (y_ready) phase <= Y_OUTPUT;
                Y_OUTPUT: if (out_valid && out_ready) begin
                    if (!luma_index[1])
                        internal_above[64*int'(luma_index[0])+:64] <= reconstructed[448+:64];
                    if (!luma_index[0])
                        for (int row = 0; row < 8; row++)
                            internal_west[64*int'(luma_index[1]) + 8*row+:8] <= reconstructed[8*(8*row+7)+:8];
                    if (luma_index == 0) internal_corner <= reconstructed[504+:8];
                    {scale_input, scale_output} <= '0;
                    luma_index <= luma_index + 1'b1;
                    if (luma_index == 3) phase <= CHROMA_START;
                    else phase <= y_error ? IDLE : Y_SCALE;
                end
                CHROMA_START: if (chroma_ready) phase <= CHROMA_ROWS;
                CHROMA_ROWS: if (chroma_valid) begin
                    chroma_pixels[64*chroma_row_index+:64] <= chroma_row;
                    if (chroma_last) phase <= chroma_error ? FAILED : CHROMA_OUTPUT;
                end
                CHROMA_OUTPUT: if (out_ready) begin
                    chroma_plane <= 1;
                    phase <= chroma_plane ? IDLE : CHROMA_START;
                end
                FAILED: if (out_ready) phase <= IDLE;
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
