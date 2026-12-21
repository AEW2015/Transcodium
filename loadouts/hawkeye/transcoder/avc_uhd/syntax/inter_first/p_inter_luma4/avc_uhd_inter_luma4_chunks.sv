// Reconstruct sixteen luma 4x4 blocks into the standard four 8x8 output chunks.
module avc_uhd_inter_luma4_chunks (
    input  logic clk, reset,
    input  logic start_valid,
    output logic start_ready,
    input  logic [5:0] qp,
    input  logic [127:0] weights,
    input  logic [4095:0] levels,
    input  logic [2047:0] prediction,
    output logic out_valid,
    input  logic out_ready,
    output logic [1:0] out_index,
    output logic [511:0] pixels,
    output logic out_error
);
    typedef enum logic [2:0] {IDLE, SUBMIT, BLOCK_RESULT, CHUNK_RESULT, FAILED} phase_t;
    phase_t phase;
    logic [3:0] block_index;
    logic [127:0] block_prediction, block_pixels;
    logic block_ready, block_valid, block_error;

    assign start_ready = !reset && phase == IDLE;
    assign out_valid = !reset && (phase == CHUNK_RESULT || phase == FAILED);
    assign out_index = block_index[3:2];
    assign out_error = phase == FAILED;

    for (genvar row = 0; row < 4; row++) begin : prediction_rows
        for (genvar col = 0; col < 4; col++) begin : columns
            assign block_prediction[8*(row*4+col)+:8] =
                prediction[8 * {block_index[3], block_index[1], 2'(row), block_index[2], block_index[0], 2'(col)}+:8];
        end
    end

    avc_uhd_inter_luma4_reconstruct worker (
        .clk, .reset, .in_valid(phase == SUBMIT), .in_ready(block_ready),
        .qp, .weights, .prediction(block_prediction), .levels(levels[256*block_index+:256]),
        .out_valid(block_valid), .out_ready(phase == BLOCK_RESULT), .pixels(block_pixels), .out_error(block_error)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= IDLE;
            block_index <= 0;
        end else case (phase)
            IDLE: if (start_valid && start_ready) begin
                block_index <= 0;
                phase <= SUBMIT;
            end
            SUBMIT: if (block_ready) phase <= BLOCK_RESULT;
            BLOCK_RESULT: if (block_valid) begin
                for (int row = 0; row < 4; row++)
                    for (int col = 0; col < 4; col++)
                        pixels[8 * {block_index[1], 2'(row), block_index[0], 2'(col)}+:8] <= block_pixels[8*(4*row+col)+:8];
                if (block_error) phase <= FAILED;
                else if (block_index[1:0] == 3) phase <= CHUNK_RESULT;
                else begin
                    block_index <= block_index + 1'b1;
                    phase <= SUBMIT;
                end
            end
            CHUNK_RESULT: if (out_ready) begin
                block_index <= block_index + 1'b1;
                phase <= block_index == 15 ? IDLE : SUBMIT;
            end
            FAILED: if (out_ready) phase <= IDLE;
            default: phase <= IDLE;
        endcase
    end
endmodule
