// Row-major four-sample groups for an unweighted single-reference P macroblock.
// Positions remain signed until the reference window reader applies edge clamping.
module avc_uhd_inter_p_group_requests #(
    parameter int LUMA_WIDTH = 3840,
    parameter int LUMA_HEIGHT = 2160,
    parameter int REFERENCE_BITS = 16
) (
    input  logic clk, reset, cancel,
    input  logic start_valid,
    output logic start_ready,
    input  logic [REFERENCE_BITS-1:0] reference_handle,
    input  logic [11:0] origin_x, origin_y,
    input  logic [1:0] partition_shape,
    input  logic [3:0][15:0] motion_x_qpel, motion_y_qpel,

    output logic group_valid,
    input  logic group_ready,
    output logic [REFERENCE_BITS-1:0] group_handle,
    output logic [1:0] group_plane,
    output logic [3:0] group_x, group_y,
    output logic signed [15:0] group_anchor_x, group_anchor_y,
    output logic [2:0] group_fraction_x, group_fraction_y,
    output logic group_last, group_error
);
    typedef logic signed [15:0] coordinate_t;
    localparam logic [1:0] SPLIT_8X16 = 2'd1, SPLIT_16X8 = 2'd2, SPLIT_8X8 = 2'd3;

    logic active;
    logic [1:0] shape, x_word, plane, partition_index;
    logic [3:0] row;
    logic [11:0] saved_x, saved_y;
    logic [3:0][15:0] saved_mv_x, saved_mv_y;
    coordinate_t mv_x, mv_y;
    logic luma, right, bottom, last_word, last_row, retire;

    assign luma = plane == 0;
    assign right = luma ? x_word[1] : x_word[0];
    assign bottom = luma ? row[3] : row[2];
    always_comb begin
        case (shape)
            SPLIT_8X16: partition_index = {1'b0, right};
            SPLIT_16X8: partition_index = {1'b0, bottom};
            SPLIT_8X8:  partition_index = {bottom, right};
            default:    partition_index = 0;
        endcase
    end
    assign mv_x = coordinate_t'(saved_mv_x[partition_index]);
    assign mv_y = coordinate_t'(saved_mv_y[partition_index]);
    assign group_plane = plane;
    assign group_x = {x_word, 2'b00};
    assign group_y = row;
    assign group_anchor_x = coordinate_t'({1'b0, (luma ? saved_x : {1'b0, saved_x[11:1]})}) +
                            coordinate_t'({1'b0, group_x}) + (luma ? mv_x >>> 2 : mv_x >>> 3);
    assign group_anchor_y = coordinate_t'({1'b0, (luma ? saved_y : {1'b0, saved_y[11:1]})}) +
                            coordinate_t'({1'b0, row}) + (luma ? mv_y >>> 2 : mv_y >>> 3);
    assign group_fraction_x = {(!luma && mv_x[2]), mv_x[1:0]};
    assign group_fraction_y = {(!luma && mv_y[2]), mv_y[1:0]};
    assign last_word = x_word == (luma ? 2'd3 : 2'd1);
    assign last_row = row == (luma ? 4'd15 : 4'd7);
    assign group_valid = !reset && active;
    assign group_last = group_error || (plane == 2 && last_word && last_row);
    assign retire = group_valid && group_ready && group_last;
    assign start_ready = !reset && (!active || retire);

    always_ff @(posedge clk) begin
        if (reset || cancel) begin
            active <= 0;
            group_error <= 0;
        end else if (start_ready && start_valid) begin
            active <= 1;
            {saved_x, saved_y, shape, saved_mv_x, saved_mv_y, group_handle} <=
                {origin_x, origin_y, partition_shape, motion_x_qpel, motion_y_qpel, reference_handle};
            {x_word, row, plane} <= '0;
            group_error <= origin_x > 12'(LUMA_WIDTH - 16) || origin_y > 12'(LUMA_HEIGHT - 16) ||
                           origin_x[3:0] != 0 || origin_y[3:0] != 0;
        end else if (group_valid && group_ready) begin
            if (group_last) active <= 0;
            else if (!last_word) x_word <= x_word + 1'b1;
            else begin
                x_word <= 0;
                if (!last_row) row <= row + 1'b1;
                else begin
                    row <= 0;
                    plane <= plane + 1'b1;
                end
            end
        end
    end
endmodule
