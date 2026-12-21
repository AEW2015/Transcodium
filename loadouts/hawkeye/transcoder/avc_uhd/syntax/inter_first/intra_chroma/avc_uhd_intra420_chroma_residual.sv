// Apply the native chroma DC and AC blocks to two 8x8 intra predictors.
module avc_uhd_intra420_chroma_residual (
    input  logic          clk, reset,
    input  logic          in_valid,
    output logic          in_ready,
    input  logic [5:0]    cb_qp, cr_qp,
    input  logic [127:0]  cb_weights, cr_weights,
    input  logic [1023:0] prediction_planes,
    input  logic [2559:0] levels,
    output logic          out_valid,
    input  logic          out_ready,
    output logic [1023:0] pixels,
    output logic          out_error
);
    typedef enum logic [1:0] {IDLE, PROCESS, RESULT} phase_t;
    phase_t phase;
    logic [3:0] index;
    logic [2:0] input_tile, output_tile;
    logic [127:0] prediction, output_tile_pixels;
    logic worker_start_ready, worker_in_ready, worker_out_valid, worker_last, worker_error;

    assign input_tile = 3'(index - 4'd2);
    assign in_ready = !reset && phase == IDLE && worker_start_ready;
    assign out_valid = !reset && phase == RESULT;

    for (genvar row = 0; row < 4; row++) begin : prediction_rows
        for (genvar col = 0; col < 4; col++) begin : columns
            assign prediction[8*(row*4+col)+:8] =
                prediction_planes[8 * {input_tile[2:1], 2'(row), input_tile[0], 2'(col)}+:8];
        end
    end

    avc_uhd_i16_chroma_reconstruct worker (
        .clk, .reset, .start_valid(in_valid && in_ready), .start_ready(worker_start_ready),
        .cb_qp, .cr_qp, .cb_weights, .cr_weights,
        .in_valid(phase == PROCESS && index < 10), .in_ready(worker_in_ready), .in_error(1'b0),
        .in_levels(levels[256*index+:256]), .prediction,
        .out_valid(worker_out_valid), .out_ready(phase == PROCESS), .out_index(output_tile),
        .pixels(output_tile_pixels), .out_last(worker_last), .out_error(worker_error)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= IDLE;
            index <= 0;
            out_error <= 0;
        end else begin
            case (phase)
                IDLE: if (in_valid && in_ready) begin
                    index <= 0;
                    out_error <= 0;
                    phase <= PROCESS;
                end
                PROCESS: begin
                    if (index < 10 && worker_in_ready) index <= index + 1'b1;
                    if (worker_out_valid) begin
                        for (int row = 0; row < 4; row++)
                            for (int col = 0; col < 4; col++)
                                pixels[8 * {output_tile[2:1], 2'(row), output_tile[0], 2'(col)}+:8] <=
                                    output_tile_pixels[8*(row*4+col)+:8];
                        if (worker_last) begin
                            out_error <= worker_error;
                            phase <= RESULT;
                        end
                    end
                end
                RESULT: if (out_ready) phase <= IDLE;
                default: phase <= IDLE;
            endcase
        end
    end
endmodule
