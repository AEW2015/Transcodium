// Gather a clamped interpolation window from aligned 32-byte reference row beats.
module avc_uhd_qpel_reference_window #(
    parameter int REFERENCE_BITS = 16,
    parameter int WIDTH = 3840,
    parameter int HEIGHT = 2160,
    parameter int WINDOW_ROWS = 6, WINDOW_COLUMNS = 9,
    parameter int LEFT_HALO = 2, TOP_HALO = 2,
    parameter int FRACTION_BITS = 2
) (
    input  logic clk, reset,
    input  logic invalidate_valid,
    output logic invalidate_ready,

    input  logic request_valid,
    output logic request_ready,
    input  logic [REFERENCE_BITS-1:0] request_handle,
    input  logic signed [15:0] request_x, request_y,
    input  logic [FRACTION_BITS-1:0] request_fraction_x, request_fraction_y,

    output logic window_valid,
    input  logic window_ready,
    output logic window_error,
    output logic [FRACTION_BITS-1:0] window_fraction_x, window_fraction_y,
    output logic [WINDOW_ROWS-1:0][WINDOW_COLUMNS-1:0][7:0] window,

    output logic fetch_valid,
    input  logic fetch_ready,
    output logic [REFERENCE_BITS-1:0] fetch_handle,
    output logic [11:0] fetch_x, fetch_y,
    input  logic fetch_response_valid,
    output logic fetch_response_ready,
    input  logic [255:0] fetch_response_data,
    input  logic fetch_response_error
);
    localparam int ROW_BITS = $clog2(WINDOW_ROWS);
    localparam int SLOTS = 2 << ROW_BITS;
    typedef logic [11:0] coordinate_t;
    typedef logic [6:0] beat_x_t;
    typedef logic [ROW_BITS:0] slot_t;
    typedef struct packed {
        logic [REFERENCE_BITS-1:0] handle;
        coordinate_t y;
        beat_x_t x;
    } beat_tag_t;

    logic pending_window, pending_fetch, saved_error, missing;
    logic [REFERENCE_BITS-1:0] saved_handle;
    logic signed [15:0] anchor_x, anchor_y;
    logic [FRACTION_BITS-1:0] saved_fraction_x, saved_fraction_y;
    coordinate_t window_x[WINDOW_COLUMNS], window_y[WINDOW_ROWS];
    logic [SLOTS-1:0] valid;
    beat_tag_t cache_tag[SLOTS], missing_tag, fetching_tag;
    logic [255:0] cache_data[SLOTS];
    slot_t response_slot;

    function automatic coordinate_t clamp_coordinate(input int coordinate, limit);
        if (coordinate < 0) return 0;
        if (coordinate >= limit) return coordinate_t'(limit - 1);
        return coordinate_t'(coordinate);
    endfunction

    function automatic slot_t slot(input logic [ROW_BITS-1:0] row, input logic odd_beat);
        return {row, odd_beat};
    endfunction

    always_comb begin
        for (int column = 0; column < WINDOW_COLUMNS; ++column)
            window_x[column] = clamp_coordinate(int'(anchor_x) - LEFT_HALO + column, WIDTH);
        for (int row = 0; row < WINDOW_ROWS; ++row)
            window_y[row] = clamp_coordinate(int'(anchor_y) - TOP_HALO + row, HEIGHT);

        missing = 0;
        missing_tag = '0;
        for (int row = 0; row < WINDOW_ROWS; ++row) begin
            beat_tag_t left_tag, right_tag;
            slot_t left_slot, right_slot;
            left_tag = {saved_handle, window_y[row], window_x[0][11:5]};
            right_tag = {saved_handle, window_y[row], window_x[WINDOW_COLUMNS-1][11:5]};
            left_slot = slot(left_tag.y[ROW_BITS-1:0], left_tag.x[0]);
            right_slot = slot(right_tag.y[ROW_BITS-1:0], right_tag.x[0]);
            if (!missing && (!valid[left_slot] || cache_tag[left_slot] != left_tag)) begin
                missing = 1;
                missing_tag = left_tag;
            end
            if (!missing && (!valid[right_slot] || cache_tag[right_slot] != right_tag)) begin
                missing = 1;
                missing_tag = right_tag;
            end
            for (int column = 0; column < WINDOW_COLUMNS; ++column) begin
                slot_t column_slot;
                column_slot = (window_x[column][5] == left_tag.x[0]) ? left_slot : right_slot;
                window[row][column] = cache_data[column_slot][8 * window_x[column][4:0] +: 8];
            end
        end
    end

    assign window_valid = !reset && pending_window && (saved_error || (!pending_fetch && !missing));
    assign window_error = saved_error;
    assign {window_fraction_x, window_fraction_y} = {saved_fraction_x, saved_fraction_y};
    assign invalidate_ready = !reset && !pending_window && !pending_fetch;
    assign request_ready = !reset && !invalidate_valid && (!pending_window || (window_valid && window_ready));
    assign fetch_valid = !reset && pending_window && !pending_fetch && !saved_error && missing;
    assign {fetch_handle, fetch_y, fetch_x} = {missing_tag.handle, missing_tag.y, missing_tag.x, 5'b0};
    assign fetch_response_ready = !reset && pending_fetch;
    assign response_slot = slot(fetching_tag.y[ROW_BITS-1:0], fetching_tag.x[0]);

    always_ff @(posedge clk) begin
        if (reset) begin
            valid <= '0;
            pending_window <= 0;
            pending_fetch <= 0;
            saved_error <= 0;
        end else begin
            if (invalidate_valid && invalidate_ready) valid <= '0;
            if (request_valid && request_ready) begin
                {saved_handle, anchor_x, anchor_y} <= {request_handle, request_x, request_y};
                {saved_fraction_x, saved_fraction_y} <= {request_fraction_x, request_fraction_y};
                pending_window <= 1;
                saved_error <= 0;
            end else if (window_valid && window_ready) begin
                pending_window <= 0;
            end

            if (fetch_valid && fetch_ready) begin
                pending_fetch <= 1;
                fetching_tag <= missing_tag;
            end
            if (fetch_response_valid && fetch_response_ready) begin
                pending_fetch <= 0;
                if (fetch_response_error) begin
                    saved_error <= 1;
                end else begin
                    valid[response_slot] <= 1;
                    cache_tag[response_slot] <= fetching_tag;
                    cache_data[response_slot] <= fetch_response_data;
                end
            end
        end
    end
endmodule
