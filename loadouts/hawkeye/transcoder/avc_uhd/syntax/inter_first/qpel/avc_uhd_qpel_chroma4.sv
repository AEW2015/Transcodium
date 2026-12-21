// Four adjacent unweighted H.264 4:2:0 predictions from two edge-clamped rows.
module avc_uhd_qpel_chroma4 (
    input  logic clk, reset,
    input  logic in_valid,
    output logic in_ready,
    input  logic [2:0] fraction_x, fraction_y,
    input  logic [1:0][4:0][7:0] window,
    output logic out_valid,
    input  logic out_ready,
    output logic [3:0][7:0] pixels
);
    typedef logic [10:0] horizontal_t;

    logic stage_valid, advance_output;
    logic [2:0] saved_fraction_y;
    horizontal_t horizontal[2][4];

    function automatic horizontal_t blend_row(input logic [7:0] left, right, input logic [2:0] fraction);
        logic signed [8:0] delta;
        delta = $signed({1'b0, right}) - $signed({1'b0, left});
        return horizontal_t'($signed({1'b0, left, 3'b0}) + delta * $signed({1'b0, fraction}));
    endfunction

    function automatic logic [7:0] blend_rows(input horizontal_t above, below, input logic [2:0] fraction);
        logic signed [11:0] delta;
        logic signed [14:0] rounded;
        delta = $signed({1'b0, below}) - $signed({1'b0, above});
        rounded = $signed({1'b0, above, 3'b0}) + delta * $signed({1'b0, fraction}) + 15'sd32;
        return 8'(rounded >>> 6);
    endfunction

    assign advance_output = !out_valid || out_ready;
    assign in_ready = !reset && (!stage_valid || advance_output);

    always_ff @(posedge clk) begin
        if (reset) begin
            stage_valid <= 0;
            out_valid <= 0;
        end else begin
            if (in_ready) begin
                stage_valid <= in_valid;
                if (in_valid) begin
                    saved_fraction_y <= fraction_y;
                    for (int row = 0; row < 2; ++row)
                        for (int lane = 0; lane < 4; ++lane)
                            horizontal[row][lane] <= blend_row(window[row][lane], window[row][lane + 1], fraction_x);
                end
            end
            if (advance_output) begin
                out_valid <= stage_valid;
                if (stage_valid)
                    for (int lane = 0; lane < 4; ++lane)
                        pixels[lane] <= blend_rows(horizontal[0][lane], horizontal[1][lane], saved_fraction_y);
            end
        end
    end
endmodule
