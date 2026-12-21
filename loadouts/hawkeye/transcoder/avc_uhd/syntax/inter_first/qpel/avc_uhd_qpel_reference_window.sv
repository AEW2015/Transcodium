// Gather a clamped interpolation window from aligned 32-byte reference row beats.
module avc_uhd_qpel_reference_window #(
    parameter int REFERENCE_BITS = 16,
    parameter int WIDTH = 3840,
    parameter int HEIGHT = 2160,
    parameter int WINDOW_ROWS = 6, WINDOW_COLUMNS = 9,
    parameter int LEFT_HALO = 2, TOP_HALO = 2,
    parameter int FRACTION_BITS = 2,
    parameter bit SELECTIVE_TAPS = 0,
    parameter int MAX_OUTSTANDING = 1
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
    localparam int FETCH_BITS = MAX_OUTSTANDING > 1 ? $clog2(MAX_OUTSTANDING) : 1;
    localparam int FETCH_DEPTH = 1 << FETCH_BITS;
    typedef logic [11:0] coordinate_t;
    typedef logic [6:0] beat_x_t;
    typedef logic [ROW_BITS:0] slot_t;
    typedef logic [$clog2(WINDOW_COLUMNS)-1:0] column_t;
    typedef struct packed {
        logic active;
        column_t first, last;
    } tap_extent_t;
    typedef struct packed {
        logic [REFERENCE_BITS-1:0] handle;
        coordinate_t y;
        beat_x_t x;
    } beat_tag_t;

    logic pending_window, saved_error, missing, held_offer, issue, response;
    logic [REFERENCE_BITS-1:0] saved_handle;
    logic signed [15:0] anchor_x, anchor_y;
    logic [FRACTION_BITS-1:0] saved_fraction_x, saved_fraction_y;
    coordinate_t window_x[WINDOW_COLUMNS], window_y[WINDOW_ROWS];
    logic [SLOTS-1:0] valid, inflight;
    beat_tag_t cache_tag[SLOTS], missing_tag, offer_tag, held_tag, returning_tag;
    beat_tag_t request_queue[FETCH_DEPTH];
    logic [FETCH_BITS-1:0] read_index, write_index;
    logic [FETCH_BITS:0] outstanding;
    logic [255:0] cache_data[SLOTS];
    slot_t offer_slot, response_slot;

    function automatic coordinate_t clamp_coordinate(input int coordinate, limit);
        if (coordinate < 0) return 0;
        if (coordinate >= limit) return coordinate_t'(limit - 1);
        return coordinate_t'(coordinate);
    endfunction

    function automatic slot_t slot(input logic [ROW_BITS-1:0] row, input logic odd_beat);
        return {row, odd_beat};
    endfunction

    function automatic tap_extent_t taps_in_row(input int row);
        tap_extent_t extent;
        extent = {1'b1, column_t'(0), column_t'(WINDOW_COLUMNS - 1)};
        if (SELECTIVE_TAPS && WINDOW_ROWS == 2 && WINDOW_COLUMNS == 5 && FRACTION_BITS == 3 &&
            LEFT_HALO == 0 && TOP_HALO == 0) begin
            extent.active = row == 0 || saved_fraction_y != 0;
            if (saved_fraction_x == 0) extent.last = column_t'(3);
        end
        if (SELECTIVE_TAPS && WINDOW_ROWS == 6 && WINDOW_COLUMNS == 9 && FRACTION_BITS == 2 &&
            LEFT_HALO == 2 && TOP_HALO == 2) begin
            if (saved_fraction_y == 0) extent.active = row == 2;
            if (saved_fraction_x == 0) begin
                extent.first = column_t'(2);
                extent.last = column_t'(5);
            end else if (saved_fraction_x[0] && saved_fraction_y[0] && row != 2 + int'(saved_fraction_y[1])) begin
                // Odd/odd luma combines one horizontal row with four vertical columns.
                extent.first = column_t'(2 + int'(saved_fraction_x[1]));
                extent.last = column_t'(5 + int'(saved_fraction_x[1]));
            end
        end
        return extent;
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
            tap_extent_t extent;
            extent = taps_in_row(row);
            left_tag = {saved_handle, window_y[row], window_x[extent.first][11:5]};
            right_tag = {saved_handle, window_y[row], window_x[extent.last][11:5]};
            left_slot = slot(left_tag.y[ROW_BITS-1:0], left_tag.x[0]);
            right_slot = slot(right_tag.y[ROW_BITS-1:0], right_tag.x[0]);
            if (extent.active && !missing && !inflight[left_slot] && (!valid[left_slot] || cache_tag[left_slot] != left_tag)) begin
                missing = 1;
                missing_tag = left_tag;
            end
            if (extent.active && !missing && !inflight[right_slot] && (!valid[right_slot] || cache_tag[right_slot] != right_tag)) begin
                missing = 1;
                missing_tag = right_tag;
            end
            for (int column = 0; column < WINDOW_COLUMNS; ++column) begin
                slot_t column_slot;
                column_slot = (window_x[column][5] == left_tag.x[0]) ? left_slot : right_slot;
                window[row][column] = extent.active && column >= int'(extent.first) && column <= int'(extent.last) ?
                                      cache_data[column_slot][8 * window_x[column][4:0] +: 8] : 0;
            end
        end
    end

    assign window_valid = !reset && pending_window && outstanding == 0 && !held_offer && (saved_error || !missing);
    assign window_error = saved_error;
    assign {window_fraction_x, window_fraction_y} = {saved_fraction_x, saved_fraction_y};
    assign invalidate_ready = !reset && !pending_window && outstanding == 0 && !held_offer;
    assign request_ready = !reset && !invalidate_valid && (!pending_window || (window_valid && window_ready));
    assign fetch_valid = !reset && (held_offer || (pending_window && !saved_error && missing &&
                                                   outstanding < (FETCH_BITS + 1)'(MAX_OUTSTANDING)));
    assign offer_tag = held_offer ? held_tag : missing_tag;
    assign {fetch_handle, fetch_y, fetch_x} = {offer_tag.handle, offer_tag.y, offer_tag.x, 5'b0};
    assign fetch_response_ready = !reset && outstanding != 0;
    assign issue = fetch_valid && fetch_ready;
    assign response = fetch_response_valid && fetch_response_ready;
    assign returning_tag = request_queue[read_index];
    assign offer_slot = slot(offer_tag.y[ROW_BITS-1:0], offer_tag.x[0]);
    assign response_slot = slot(returning_tag.y[ROW_BITS-1:0], returning_tag.x[0]);

    always_ff @(posedge clk) begin
        if (reset) begin
            valid <= '0;
            inflight <= '0;
            pending_window <= 0;
            saved_error <= 0;
            held_offer <= 0;
            {read_index, write_index, outstanding} <= '0;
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

            // Keep a stalled offer stable, including while an earlier read reports an error.
            if (fetch_valid && !fetch_ready && !held_offer) begin
                held_offer <= 1;
                held_tag <= offer_tag;
            end
            case ({issue, response})
                2'b10: outstanding <= outstanding + 1'b1;
                2'b01: outstanding <= outstanding - 1'b1;
                default: ;
            endcase
            if (issue) begin
                held_offer <= 0;
                inflight[offer_slot] <= 1;
                request_queue[write_index] <= offer_tag;
                write_index <= write_index + 1'b1;
            end
            if (response) begin
                inflight[response_slot] <= 0;
                read_index <= read_index + 1'b1;
                if (fetch_response_error) begin
                    saved_error <= 1;
                end else if (!saved_error) begin
                    valid[response_slot] <= 1;
                    cache_tag[response_slot] <= returning_tag;
                    cache_data[response_slot] <= fetch_response_data;
                end
            end
        end
    end
endmodule
