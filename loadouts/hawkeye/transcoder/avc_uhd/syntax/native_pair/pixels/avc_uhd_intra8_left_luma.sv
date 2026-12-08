// Reconstruct an Intra8 macroblock on the first slice row with a causal external left edge.
// Earlier pixels are retired to the internal prediction edges in TL/TR/BL/BR order.
module avc_uhd_intra8_left_luma (
    input  logic clk, reset,
    input  logic start_valid,
    output logic start_ready,
    input  logic [5:0] qp,
    input  logic [511:0] weights,
    input  logic [15:0] modes,
    input  logic external_left_available,
    input  logic [127:0] external_left,
    input  logic residual_valid,
    output logic residual_ready,
    input  logic residual_error,
    input  logic [1023:0] residual_levels,
    output logic out_valid,
    input  logic out_ready,
    output logic [1:0] out_index,
    output logic [511:0] pixels,
    output logic out_last, out_error
);
    typedef enum logic [2:0] {IDLE, RESIDUAL, SCALE, RECONSTRUCT, OUTPUT_PIXELS} phase_t;
    phase_t phase;
    logic [5:0] saved_qp;
    logic [511:0] saved_weights;
    logic [15:0] saved_modes;
    logic [1023:0] levels, coefficients;
    logic [6:0] scale_input;
    logic [5:0] scale_output;
    logic scale_ready, scale_valid, scale_error, failed;
    logic signed [15:0] scaled;
    logic recon_ready, recon_valid, recon_error;
    logic [511:0] reconstructed;
    logic [63:0] top_edges[2], left_edges[2];
    logic [7:0] corner;
    logic left_available, corner_available;
    logic [63:0] block_left;
    logic [7:0] block_corner;
    logic saved_left_available;
    logic [127:0] saved_left;

    assign start_ready = !reset && phase == IDLE;
    assign residual_ready = !reset && phase == RESIDUAL;
    assign out_valid = !reset && phase == OUTPUT_PIXELS && (recon_valid || failed);
    assign out_error = failed || recon_error;
    assign out_last = out_index == 2'd3 || out_error;
    assign pixels = failed ? '0 : reconstructed;
    assign left_available = out_index[0] || saved_left_available;
    assign corner_available = out_index[1] && left_available;
    assign block_left = out_index[0] ? left_edges[out_index[1]] : saved_left[64*out_index[1]+:64];
    assign block_corner = out_index[0] ? corner : saved_left[63:56];

    avc_uhd_inverse_scale scale (
        .clk, .reset, .in_valid(phase == SCALE && !scale_input[6]), .in_ready(scale_ready),
        .size8(1'b1), .dc_prescaled(1'b0), .row(scale_input[5:3]), .column(scale_input[2:0]),
        .qp(saved_qp), .weight(saved_weights[8*scale_input[5:0]+:8]), .level(levels[16*scale_input[5:0]+:16]),
        .out_valid(scale_valid), .out_ready(phase == SCALE), .scaled, .scale_error
    );

    avc_uhd_intra8_reconstruct reconstruct (
        .clk, .reset, .in_valid(phase == RECONSTRUCT), .in_ready(recon_ready),
        .mode(saved_modes[4*out_index+:4]), .top_available(out_index[1]),
        .top_right_available(out_index == 2'd2), .left_available,
        .corner_available, .top_edge({top_edges[1], top_edges[out_index[0]]}),
        .left_edge(block_left), .corner(block_corner), .coefficients,
        .out_valid(recon_valid), .out_ready(phase == OUTPUT_PIXELS && out_ready),
        .pixels(reconstructed), .out_error(recon_error)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= IDLE;
        end else begin
            case (phase)
                IDLE: if (start_valid) begin
                    saved_weights <= weights;
                    saved_qp <= qp;
                    saved_modes <= modes;
                    saved_left <= external_left;
                    saved_left_available <= external_left_available;
                    out_index <= 0;
                    failed <= 0;
                    phase <= RESIDUAL;
                end
                RESIDUAL: if (residual_valid) begin
                    levels <= residual_levels;
                    scale_input <= 0;
                    scale_output <= 0;
                    failed <= residual_error;
                    phase <= residual_error ? OUTPUT_PIXELS : SCALE;
                end
                SCALE: begin
                    if (!scale_input[6] && scale_ready) scale_input <= scale_input + 1'b1;
                    if (scale_valid) begin
                        coefficients[16*scale_output+:16] <= scaled;
                        failed <= failed || scale_error;
                        scale_output <= scale_output + 1'b1;
                        if (scale_output == 63)
                            phase <= failed || scale_error ? OUTPUT_PIXELS : RECONSTRUCT;
                    end
                end
                RECONSTRUCT: if (recon_ready) phase <= OUTPUT_PIXELS;
                OUTPUT_PIXELS: if (out_valid && out_ready) begin
                    if (out_last) phase <= IDLE;
                    else begin
                        if (!out_index[1]) top_edges[out_index[0]] <= reconstructed[448+:64];
                        if (!out_index[0])
                            for (integer row = 0; row < 8; row = row + 1)
                                left_edges[out_index[1]][8*row+:8] <= reconstructed[64*row+56+:8];
                        if (out_index == 0) corner <= reconstructed[504+:8];
                        out_index <= out_index + 1'b1;
                        phase <= RESIDUAL;
                    end
                end
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
