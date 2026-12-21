// Collect the established Intra16 and 4:2:0 chroma predictor rows for 4x4 reconstruction.
module avc_uhd_prediction_blocks (
    input logic clk, reset,
    input logic start, predict_luma,
    output logic ready, y_done, chroma_done, error,
    input logic [1:0] luma_mode, chroma_mode,
    input logic above_available, left_available, corner_available,
    input logic [255:0] above, left,
    input logic [23:0] corner,
    input logic [3:0] y_index,
    input logic [2:0] c_index,
    output logic [127:0] y_block, c_block
);
    logic y_ready, y_valid, y_last, y_error;
    logic [127:0] y_row;
    logic [3:0] y_row_index;
    logic [2047:0] y_prediction;
    logic [1:0] c_ready, c_valid, c_last, c_error, c_done;
    logic [63:0] c_row[2];
    logic [2:0] c_row_index[2];
    logic [511:0] c_prediction[2];
    logic [3:0] y_x, y_y;
    logic [2:0] c_x, c_y;

    assign ready = (&c_ready) && (!predict_luma || y_ready);
    assign chroma_done = &c_done;
    assign y_x = {y_index[2], y_index[0], 2'b00};
    assign y_y = {y_index[3], y_index[1], 2'b00};
    assign c_x = {c_index[0], 2'b00};
    assign c_y = {c_index[1], 2'b00};
    for (genvar row = 0; row < 4; row++) begin : block_rows
        assign y_block[32*row+:32] = y_prediction[128*(int'(y_y)+row)+8*int'(y_x)+:32];
        assign c_block[32*row+:32] = c_prediction[c_index[2]][64*(int'(c_y)+row)+8*int'(c_x)+:32];
    end

    avc_uhd_intra16_predict y_predictor (
        .clk, .reset, .in_valid(start && predict_luma), .in_ready(y_ready), .mode(luma_mode),
        .top_available(above_available), .left_available, .corner_available,
        .top_edge(above[127:0]), .left_edge(left[127:0]), .corner(corner[7:0]),
        .out_valid(y_valid), .out_ready(1'b1), .pixels(y_row), .row_index(y_row_index),
        .out_last(y_last), .out_error(y_error)
    );

    for (genvar plane = 0; plane < 2; plane++) begin : chroma_plane
        avc_uhd_chroma_intra_predict chroma_predictor (
            .clk, .reset, .in_valid(start), .in_ready(c_ready[plane]), .mode(chroma_mode),
            .top_available({2{above_available}}), .left_available({2{left_available}}), .corner_available,
            .top_edge(above[128+64*plane+:64]), .left_edge(left[128+64*plane+:64]), .corner(corner[8+8*plane+:8]),
            .out_valid(c_valid[plane]), .out_ready(1'b1), .pixels(c_row[plane]), .row_index(c_row_index[plane]),
            .out_last(c_last[plane]), .out_error(c_error[plane])
        );
    end

    always_ff @(posedge clk) begin
        if (reset || start) begin
            y_done <= 0;
            c_done <= 0;
            error <= 0;
        end else begin
            if (y_valid) begin
                y_prediction[128*y_row_index+:128] <= y_row;
                if (y_last) y_done <= 1;
            end
            for (int plane = 0; plane < 2; plane++) begin
                if (c_valid[plane]) begin
                    c_prediction[plane][64*c_row_index[plane]+:64] <= c_row[plane];
                    if (c_last[plane]) c_done[plane] <= 1;
                end
            end
            if ((y_valid && y_error) || (|(c_valid & c_error))) error <= 1;
        end
    end
endmodule
