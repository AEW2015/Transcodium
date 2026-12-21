module p_group_prediction_tb (
    input logic clk, reset,
    input logic start_valid,
    output logic start_ready,
    input logic [15:0] reference_handle,
    input logic [11:0] origin_x, origin_y,
    input logic [1:0] partition_shape,
    input logic [3:0][15:0] motion_x_qpel, motion_y_qpel,
    input logic window_valid,
    output logic window_ready,
    input logic [5:0][8:0][7:0] luma_window,
    input logic [1:0][4:0][7:0] chroma_window,
    output logic request_valid,
    output logic [15:0] group_handle,
    output logic [1:0] group_plane,
    output logic [3:0] group_x, group_y,
    output logic signed [15:0] group_anchor_x, group_anchor_y,
    output logic [2:0] group_fraction_x, group_fraction_y,
    output logic out_valid,
    input logic out_ready,
    output logic [3:0][7:0] pixels,
    output logic out_last, out_error
);
    typedef struct packed {
        logic luma, last, error;
    } output_tag_t;
    output_tag_t tags[4], head;
    logic [1:0] read_index, write_index;
    logic [2:0] used;
    logic group_valid, group_ready, group_last, group_error, luma;
    logic luma_in_ready, chroma_in_ready, luma_valid, chroma_valid;
    logic [3:0][7:0] luma_pixels, chroma_pixels;
    logic issue, pop;

    avc_uhd_inter_p_group_requests requests (
        .clk, .reset, .cancel(1'b0), .start_valid, .start_ready, .reference_handle, .origin_x, .origin_y, .partition_shape,
        .motion_x_qpel, .motion_y_qpel, .group_valid, .group_ready, .group_handle, .group_plane, .group_x, .group_y,
        .group_anchor_x, .group_anchor_y, .group_fraction_x, .group_fraction_y, .group_last, .group_error
    );
    assign luma = group_plane == 0;
    assign head = tags[read_index];
    assign out_valid = !reset && used != 0 && (head.error || (head.luma ? luma_valid : chroma_valid));
    assign out_last = head.last;
    assign out_error = head.error;
    assign pixels = head.error ? 0 : (head.luma ? luma_pixels : chroma_pixels);
    assign pop = out_valid && out_ready;
    assign request_valid = group_valid && !group_error;
    assign window_ready = request_valid && (used < 4 || pop) && (luma ? luma_in_ready : chroma_in_ready);
    assign group_ready = group_error ? (used < 4 || pop) : window_valid && window_ready;
    assign issue = group_valid && group_ready;

    avc_uhd_qpel_luma4 luma_predict (
        .clk, .reset, .in_valid(issue && luma && !group_error), .in_ready(luma_in_ready),
        .fraction_x(group_fraction_x[1:0]), .fraction_y(group_fraction_y[1:0]), .window(luma_window),
        .out_valid(luma_valid), .out_ready(pop && head.luma && !head.error), .pixels(luma_pixels)
    );
    avc_uhd_qpel_chroma4 chroma_predict (
        .clk, .reset, .in_valid(issue && !luma && !group_error), .in_ready(chroma_in_ready),
        .fraction_x(group_fraction_x), .fraction_y(group_fraction_y), .window(chroma_window),
        .out_valid(chroma_valid), .out_ready(pop && !head.luma && !head.error), .pixels(chroma_pixels)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            {read_index, write_index, used} <= '0;
        end else begin
            case ({issue, pop})
                2'b10: used <= used + 1'b1;
                2'b01: used <= used - 1'b1;
                default: ;
            endcase
            if (issue) begin
                tags[write_index] <= {luma, group_last, group_error};
                write_index <= write_index + 1'b1;
            end
            if (pop) read_index <= read_index + 1'b1;
        end
    end
endmodule
