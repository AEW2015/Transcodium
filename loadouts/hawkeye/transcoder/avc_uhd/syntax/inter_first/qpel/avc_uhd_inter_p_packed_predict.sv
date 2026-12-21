// Unweighted P prediction with aligned reference beats and ordered four-sample output.
module avc_uhd_inter_p_packed_predict #(
    parameter int LUMA_WIDTH = 3840,
    parameter int LUMA_HEIGHT = 2160,
    parameter int REFERENCE_BITS = 16,
    parameter bit SELECTIVE_TAPS = 0,
    parameter int MAX_OUTSTANDING = 1
) (
    input  logic clk, reset,
    input  logic invalidate_valid,
    output logic invalidate_ready,
    input  logic start_valid,
    output logic start_ready,
    input  logic [REFERENCE_BITS-1:0] reference_handle,
    input  logic [11:0] origin_x, origin_y,
    input  logic [1:0] partition_shape,
    input  logic [3:0][15:0] motion_x_qpel, motion_y_qpel,

    output logic fetch_valid,
    input  logic fetch_ready,
    output logic [REFERENCE_BITS-1:0] fetch_handle,
    output logic [1:0] fetch_plane,
    output logic [11:0] fetch_x, fetch_y,
    input  logic fetch_response_valid,
    output logic fetch_response_ready,
    input  logic [255:0] fetch_response_data,
    input  logic fetch_response_error,

    output logic out_valid,
    input  logic out_ready,
    output logic [1:0] out_plane,
    output logic [3:0] out_x, out_y,
    output logic [3:0][7:0] out_pixels,
    output logic out_last, out_error
);
    typedef struct packed {
        logic [1:0] plane;
        logic [3:0] x, y;
        logic last, error;
    } group_tag_t;

    group_tag_t pending_tag, head, tag_queue[4];
    logic [1:0] read_index, write_index;
    logic [2:0] used;
    logic active, pending, accepted_group, accepted_window, retire;
    logic request_ready, group_valid, group_ready, group_error, group_last, group_luma;
    logic [REFERENCE_BITS-1:0] group_handle;
    logic [1:0] group_plane;
    logic [3:0] group_x, group_y;
    logic signed [15:0] group_anchor_x, group_anchor_y;
    logic [2:0] group_fraction_x, group_fraction_y;
    logic luma, window_valid, window_ready, window_error, invalidate;
    logic luma_request_ready, chroma_request_ready, luma_invalidate_ready, chroma_invalidate_ready;
    logic luma_window_valid, chroma_window_valid, luma_window_error, chroma_window_error;
    logic [1:0] luma_fx, luma_fy;
    logic [2:0] chroma_fx, chroma_fy;
    logic [5:0][8:0][7:0] luma_window;
    logic [1:0][4:0][7:0] chroma_window;
    logic luma_fetch_valid, chroma_fetch_valid, luma_response_ready, chroma_response_ready, chroma_bank;
    logic [REFERENCE_BITS-1:0] luma_handle, chroma_handle;
    logic [11:0] luma_fetch_x, luma_fetch_y, chroma_fetch_x, chroma_fetch_y;
    logic luma_in_ready, chroma_in_ready, luma_valid, chroma_valid;
    logic [3:0][7:0] luma_pixels, chroma_pixels;

    assign start_ready = !reset && !invalidate_valid && (!active || (retire && out_last)) && request_ready;
    assign invalidate_ready = !reset && !active && !pending && used == 0 &&
                              luma_invalidate_ready && chroma_invalidate_ready;
    assign invalidate = invalidate_valid && invalidate_ready;
    avc_uhd_inter_p_group_requests #(.LUMA_WIDTH(LUMA_WIDTH), .LUMA_HEIGHT(LUMA_HEIGHT),
                                      .REFERENCE_BITS(REFERENCE_BITS)) requests (
        .clk, .reset, .cancel(accepted_window && window_error),
        .start_valid(start_valid && start_ready), .start_ready(request_ready),
        .reference_handle, .origin_x, .origin_y, .partition_shape, .motion_x_qpel, .motion_y_qpel,
        .group_valid, .group_ready, .group_handle, .group_plane, .group_x, .group_y, .group_anchor_x, .group_anchor_y,
        .group_fraction_x, .group_fraction_y, .group_last, .group_error
    );

    // Keep the shared read port owned by one window until it has returned.
    assign group_luma = group_plane == 0;
    assign luma = pending_tag.plane == 0;
    assign group_ready = active && (!pending || (accepted_window && !window_error)) &&
                         (group_error || (group_luma ? luma_request_ready : chroma_request_ready));
    assign accepted_group = group_valid && group_ready;
    assign window_valid = pending && (pending_tag.error || (luma ? luma_window_valid : chroma_window_valid));
    assign window_error = pending_tag.error || (luma ? luma_window_error : chroma_window_error);
    assign window_ready = (used < 4 || retire) && (window_error || (luma ? luma_in_ready : chroma_in_ready));
    assign accepted_window = window_valid && window_ready;

    assign fetch_valid = pending && !pending_tag.error && (luma ? luma_fetch_valid : chroma_fetch_valid);
    assign fetch_response_ready = pending && !pending_tag.error && (luma ? luma_response_ready : chroma_response_ready);
    assign {fetch_handle, fetch_x, fetch_y} = luma ? {luma_handle, luma_fetch_x, luma_fetch_y} :
                                                    {chroma_handle, chroma_fetch_x, chroma_fetch_y};
    assign fetch_plane = luma ? 2'd0 : (chroma_bank ? 2'd2 : 2'd1);
    avc_uhd_qpel_reference_window #(.WIDTH(LUMA_WIDTH), .HEIGHT(LUMA_HEIGHT),
                                    .REFERENCE_BITS(REFERENCE_BITS), .SELECTIVE_TAPS(SELECTIVE_TAPS),
                                    .MAX_OUTSTANDING(MAX_OUTSTANDING)) luma_gather (
        .clk, .reset, .invalidate_valid(invalidate), .invalidate_ready(luma_invalidate_ready),
        .request_valid(accepted_group && group_luma && !group_error), .request_ready(luma_request_ready),
        .request_handle(group_handle), .request_x(group_anchor_x), .request_y(group_anchor_y),
        .request_fraction_x(group_fraction_x[1:0]), .request_fraction_y(group_fraction_y[1:0]),
        .window_valid(luma_window_valid), .window_ready(pending && luma && window_ready),
        .window_error(luma_window_error), .window_fraction_x(luma_fx), .window_fraction_y(luma_fy), .window(luma_window),
        .fetch_valid(luma_fetch_valid), .fetch_ready(pending && luma && fetch_ready), .fetch_handle(luma_handle),
        .fetch_x(luma_fetch_x), .fetch_y(luma_fetch_y), .fetch_response_valid(pending && luma && fetch_response_valid),
        .fetch_response_ready(luma_response_ready), .fetch_response_data, .fetch_response_error
    );
    avc_uhd_qpel_reference_window #(.WIDTH(LUMA_WIDTH / 2), .HEIGHT(LUMA_HEIGHT / 2),
                                    .REFERENCE_BITS(REFERENCE_BITS + 1), .WINDOW_ROWS(2), .WINDOW_COLUMNS(5),
                                    .LEFT_HALO(0), .TOP_HALO(0), .FRACTION_BITS(3),
                                    .SELECTIVE_TAPS(SELECTIVE_TAPS), .MAX_OUTSTANDING(MAX_OUTSTANDING)) chroma_gather (
        .clk, .reset, .invalidate_valid(invalidate), .invalidate_ready(chroma_invalidate_ready),
        .request_valid(accepted_group && !group_luma && !group_error), .request_ready(chroma_request_ready),
        .request_handle({group_plane[1], group_handle}), .request_x(group_anchor_x), .request_y(group_anchor_y),
        .request_fraction_x(group_fraction_x), .request_fraction_y(group_fraction_y),
        .window_valid(chroma_window_valid), .window_ready(pending && !luma && window_ready),
        .window_error(chroma_window_error), .window_fraction_x(chroma_fx), .window_fraction_y(chroma_fy),
        .window(chroma_window), .fetch_valid(chroma_fetch_valid), .fetch_ready(pending && !luma && fetch_ready),
        .fetch_handle({chroma_bank, chroma_handle}), .fetch_x(chroma_fetch_x), .fetch_y(chroma_fetch_y),
        .fetch_response_valid(pending && !luma && fetch_response_valid), .fetch_response_ready(chroma_response_ready),
        .fetch_response_data, .fetch_response_error
    );

    assign head = tag_queue[read_index];
    assign {out_plane, out_x, out_y, out_last, out_error} = head;
    assign out_valid = !reset && used != 0 && (head.error || (head.plane == 0 ? luma_valid : chroma_valid));
    assign out_pixels = head.error ? 0 : (head.plane == 0 ? luma_pixels : chroma_pixels);
    assign retire = out_valid && out_ready;
    avc_uhd_qpel_luma4 luma_predict (
        .clk, .reset, .in_valid(accepted_window && luma && !window_error), .in_ready(luma_in_ready),
        .fraction_x(luma_fx), .fraction_y(luma_fy), .window(luma_window), .out_valid(luma_valid),
        .out_ready(retire && !head.error && head.plane == 0), .pixels(luma_pixels)
    );
    avc_uhd_qpel_chroma4 chroma_predict (
        .clk, .reset, .in_valid(accepted_window && !luma && !window_error), .in_ready(chroma_in_ready),
        .fraction_x(chroma_fx), .fraction_y(chroma_fy), .window(chroma_window), .out_valid(chroma_valid),
        .out_ready(retire && !head.error && head.plane != 0), .pixels(chroma_pixels)
    );

    always_ff @(posedge clk) begin
        if (reset) begin
            active <= 0;
            pending <= 0;
            {read_index, write_index, used} <= '0;
        end else begin
            if (start_valid && start_ready) active <= 1;
            else if (retire && out_last) active <= 0;
            if (accepted_group) begin
                pending <= 1;
                pending_tag <= {group_plane, group_x, group_y, group_last, group_error};
            end else if (accepted_window) pending <= 0;
            case ({accepted_window, retire})
                2'b10: used <= used + 1'b1;
                2'b01: used <= used - 1'b1;
                default: ;
            endcase
            if (accepted_window) begin
                tag_queue[write_index] <= {pending_tag.plane, pending_tag.x, pending_tag.y,
                                           pending_tag.last || window_error, window_error};
                write_index <= write_index + 1'b1;
            end
            if (retire) read_index <= read_index + 1'b1;
        end
    end
endmodule
