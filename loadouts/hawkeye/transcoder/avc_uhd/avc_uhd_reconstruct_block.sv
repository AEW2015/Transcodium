// H.264 section 8.5.12.2 or 8.5.13.2, followed by prediction and 8-bit clipping.
// Coefficients are already inverse-scanned and scaled. Index 0 is the low lane.
module avc_uhd_reconstruct_block #(
    parameter int SIZE = 4
) (
    input  logic                   clk, reset,
    input  logic                   in_valid,
    output logic                   in_ready,
    input  logic [16*SIZE*SIZE-1:0] coefficients,
    input  logic [8*SIZE*SIZE-1:0]  prediction,
    output logic                   out_valid,
    input  logic                   out_ready,
    output logic [8*SIZE*SIZE-1:0]  reconstructed
);
    localparam int W = 22;
    typedef logic signed [W-1:0] sample_t;
    typedef logic [SIZE*W-1:0] line_t;
    line_t row_values [SIZE], rows [SIZE], columns [SIZE];
    logic [8*SIZE*SIZE-1:0] saved_prediction, pixels;
    logic row_valid;

    wire advance = !out_valid || out_ready;
    assign in_ready = !reset && (!row_valid || advance);

    initial begin
        if (SIZE != 4 && SIZE != 8)
            $error("H.264 inverse transform size must be four or eight");
    end

    function automatic line_t inverse_line(input line_t packed_line);
        logic [8*W-1:0] unpacked;
        sample_t x[8], e[8], f[8];
        unpacked = (8*W)'(packed_line);
        for (int lane = 0; lane < 8; lane++)
            x[lane] = sample_t'(unpacked[lane*W+:W]);
        if (SIZE == 4) begin
            e[0] = x[0] + x[2];
            e[1] = x[0] - x[2];
            e[2] = (x[1] >>> 1) - x[3];
            e[3] = x[1] + (x[3] >>> 1);
            return line_t'({e[0]-e[3], e[1]-e[2], e[1]+e[2], e[0]+e[3]});
        end else begin
            e[0] = x[0] + x[4];
            e[1] = x[5] - x[3] - x[7] - (x[7] >>> 1);
            e[2] = x[0] - x[4];
            e[3] = x[1] + x[7] - x[3] - (x[3] >>> 1);
            e[4] = (x[2] >>> 1) - x[6];
            e[5] = x[7] + x[5] - x[1] + (x[5] >>> 1);
            e[6] = x[2] + (x[6] >>> 1);
            e[7] = x[3] + x[5] + x[1] + (x[1] >>> 1);
            f[0] = e[0] + e[6];
            f[1] = e[1] + (e[7] >>> 2);
            f[2] = e[2] + e[4];
            f[3] = e[3] + (e[5] >>> 2);
            f[4] = e[2] - e[4];
            f[5] = (e[3] >>> 2) - e[5];
            f[6] = e[0] - e[6];
            f[7] = e[7] - (e[1] >>> 2);
            return line_t'({f[0]-f[7], f[2]-f[5], f[4]-f[3], f[6]-f[1],
                            f[6]+f[1], f[4]+f[3], f[2]+f[5], f[0]+f[7]});
        end
    endfunction

    function automatic logic [7:0] reconstruct(input sample_t transformed, input logic [7:0] predictor);
        sample_t adjusted;
        adjusted = ((transformed + sample_t'(32)) >>> 6) + sample_t'({1'b0, predictor});
        if (adjusted < 0) return 0;
        if (adjusted > 255) return 255;
        return adjusted[7:0];
    endfunction

    for (genvar row = 0; row < SIZE; row++) begin : pack_rows
        for (genvar column = 0; column < SIZE; column++) begin : lanes
            assign row_values[row][column*W+:W] = sample_t'($signed(coefficients[(row*SIZE+column)*16+:16]));
        end
    end

    for (genvar column = 0; column < SIZE; column++) begin : pack_columns
        line_t transpose;
        for (genvar row = 0; row < SIZE; row++) begin : lanes
            localparam int PIXEL = row * SIZE + column;
            assign transpose[row*W+:W] = rows[row][column*W+:W];
            assign pixels[PIXEL*8+:8] = reconstruct(sample_t'(columns[column][row*W+:W]), saved_prediction[PIXEL*8+:8]);
        end
        assign columns[column] = inverse_line(transpose);
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            row_valid <= 0;
            out_valid <= 0;
        end else begin
            if (in_ready) begin
                row_valid <= in_valid;
                if (in_valid) begin
                    for (int row = 0; row < SIZE; row++)
                        rows[row] <= inverse_line(row_values[row]);
                    saved_prediction <= prediction;
                end
            end
            if (advance) begin
                out_valid <= row_valid;
                if (row_valid) reconstructed <= pixels;
            end
        end
    end
endmodule
