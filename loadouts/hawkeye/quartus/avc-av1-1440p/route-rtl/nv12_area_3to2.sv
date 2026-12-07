// Area decimation of tightly packed NV12 or I420 in raster plane order.
// Each axis uses [2,1] and [1,2] weights for the two outputs from three
// inputs. Round only after both axes so U and V retain their own phase.
module nv12_area_3to2 #(
    parameter int WIDTH = 3840,
    parameter int HEIGHT = 2160,
    parameter bit PLANAR_I420 = 0
) (
    input  logic        clk, rst,
    input  logic        in_valid, in_last,
    output logic        in_ready,
    input  logic [95:0] in_data,
    output logic        out_valid, out_uv, out_eol, out_last,
    input  logic        out_ready,
    output logic [63:0] out_data,
    output logic        error
);
    localparam int GROUPS = WIDTH / 12;
    localparam int COLUMN_BITS = (GROUPS > 1) ? $clog2(GROUPS) : 1;
    localparam int ROW_BITS = $clog2(HEIGHT);

    logic [COLUMN_BITS-1:0] column, stage_column;
    logic [ROW_BITS-1:0] row;
    logic [1:0] phase, stage_phase;
    logic [1:0] plane;
    logic stage_uv, stage_eol, stage_last, stage_valid;
    logic [79:0] line_sums [GROUPS];
    logic [79:0] stage_current, stage_previous;

    wire uv = plane != 0;
    wire end_of_line = column == (uv && PLANAR_I420 ? COLUMN_BITS'(GROUPS/2 - 1) : COLUMN_BITS'(GROUPS - 1));
    wire end_of_plane = end_of_line && row == (uv ? ROW_BITS'(HEIGHT/2 - 1) : ROW_BITS'(HEIGHT - 1));
    wire end_of_frame = plane == (PLANAR_I420 ? 2 : 1) && end_of_plane;
    wire advance = !out_valid || out_ready;
    wire save_row = stage_valid && stage_phase != 2;
    assign in_ready = !rst && !error && advance;

    initial begin
        if (WIDTH < 12 || WIDTH % (PLANAR_I420 ? 24 : 12) != 0 || HEIGHT < 6 || HEIGHT % 6 != 0)
            $error("area decimation requires aligned luma/chroma rows and a height multiple of six");
    end

    function automatic logic [9:0] weight(input logic [7:0] first, second, input logic right);
        return 10'(first) + 10'(second) + (right ? 10'(second) : 10'(first));
    endfunction

    function automatic logic [79:0] horizontal(input logic [95:0] samples, input logic chroma);
        for (int lane = 0; lane < 8; lane++) begin
            if (chroma) begin
                horizontal[lane*10 +: 10] = weight(samples[(6*(lane/4) + lane%2 + 2*((lane/2)%2))*8 +: 8],
                                                   samples[(6*(lane/4) + lane%2 + 2*((lane/2)%2) + 2)*8 +: 8],
                                                   lane[1]);
            end else begin
                horizontal[lane*10 +: 10] = weight(samples[(3*(lane/2) + lane%2)*8 +: 8],
                                                   samples[(3*(lane/2) + lane%2 + 1)*8 +: 8], lane[0]);
            end
        end
    endfunction

    function automatic logic [7:0] vertical(input logic [9:0] first, second, input logic bottom);
        logic [11:0] sum;
        sum = 12'(first) + 12'(second) + (bottom ? 12'(second) : 12'(first)) + 12'd4;
        return 8'(sum / 12'd9);
    endfunction

    always_ff @(posedge clk) begin
        if (rst) begin
            column <= 0;
            row <= 0;
            phase <= 0;
            plane <= 0;
            stage_valid <= 0;
            out_valid <= 0;
            error <= 0;
        end else if (advance) begin
            out_valid <= stage_valid && stage_phase != 0;
            if (stage_valid && stage_phase != 0) begin
                for (int lane = 0; lane < 8; lane++)
                    out_data[lane*8 +: 8] <= vertical(stage_previous[lane*10 +: 10],
                                                      stage_current[lane*10 +: 10], stage_phase == 2);
                out_uv <= stage_uv;
                out_eol <= stage_eol;
                out_last <= stage_last;
            end
            if (save_row)
                line_sums[stage_column] <= stage_current;

            stage_valid <= 0;
            if (in_valid && in_ready) begin
                if (in_last != end_of_frame) begin
                    error <= 1;
                end else begin
                    stage_valid <= 1;
                    stage_column <= column;
                    stage_phase <= phase;
                    stage_uv <= uv;
                    stage_eol <= end_of_line;
                    stage_last <= end_of_frame;
                    stage_current <= horizontal(in_data, uv && !PLANAR_I420);
                    stage_previous <= (save_row && stage_column == column) ? stage_current : line_sums[column];
                    if (end_of_line) begin
                        column <= 0;
                        row <= end_of_plane ? 0 : row + 1'b1;
                        phase <= phase == 2 ? 0 : phase + 1'b1;
                        if (end_of_plane)
                            plane <= end_of_frame ? 0 : plane + 1'b1;
                    end else begin
                        column <= column + 1'b1;
                    end
                end
            end
        end
    end
endmodule
