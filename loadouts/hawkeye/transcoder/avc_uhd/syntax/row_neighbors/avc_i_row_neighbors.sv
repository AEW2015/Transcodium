// Same-slice previous-row metadata and bottom samples for raster-order macroblocks.
module avc_i_row_neighbors #(
    parameter int MB_COLUMNS = 240,
    parameter int META_BITS = 35,
    localparam int COLUMN_BITS = (MB_COLUMNS > 1) ? $clog2(MB_COLUMNS) : 1
) (
    input logic clk, reset,
    input logic slice_start_valid,
    output logic slice_start_ready,
    input logic request_valid,
    output logic request_ready,
    output logic [COLUMN_BITS-1:0] column,
    output logic response_valid,
    input logic response_ready,
    output logic top_available, top_right_available, top_left_available,
    output logic [META_BITS-1:0] top_metadata, top_right_metadata,
    output logic [255:0] top_pixels, top_right_pixels,
    output logic [23:0] top_left_pixels,

    input logic retire_valid,
    output logic retire_ready,
    input logic [META_BITS-1:0] retire_metadata,
    input logic [255:0] retire_bottom_pixels
);
    localparam int BANK_DEPTH = (MB_COLUMNS + 1) / 2;
    localparam int BANK_ADDR_BITS = BANK_DEPTH > 1 ? $clog2(BANK_DEPTH) : 1;
    localparam logic [COLUMN_BITS-1:0] LAST_COLUMN = COLUMN_BITS'(MB_COLUMNS - 1);
    typedef logic [META_BITS+255:0] entry_t;
    typedef enum logic [1:0] {REQUEST, RESPONSE, RETIRE} phase_t;

    phase_t phase;
    entry_t even_columns[BANK_DEPTH], odd_columns[BANK_DEPTH];
    entry_t read_even, read_odd, top_entry, top_right_entry;
    logic [BANK_ADDR_BITS-1:0] pair_address, even_address;
    logic slice_active, have_above, have_right, read_fire, retire_fire;
    logic [23:0] preceding_top_rightmost;

    assign slice_start_ready = !reset && phase == REQUEST;
    assign request_ready = !reset && slice_active && phase == REQUEST && !slice_start_valid;
    assign response_valid = !reset && phase == RESPONSE;
    assign retire_ready = !reset && phase == RETIRE;
    assign have_right = column != LAST_COLUMN;
    assign read_fire = request_valid && request_ready && have_above;
    assign retire_fire = retire_valid && retire_ready;
    assign pair_address = BANK_ADDR_BITS'(column >> 1);
    assign even_address = pair_address + BANK_ADDR_BITS'(column[0]);

    assign top_entry = column[0] ? read_odd : read_even;
    assign top_right_entry = column[0] ? read_even : read_odd;
    assign top_available = response_valid && have_above;
    assign top_right_available = top_available && have_right;
    assign top_left_available = top_available && column != 0;
    assign {top_metadata, top_pixels} = top_available ? top_entry : '0;
    assign {top_right_metadata, top_right_pixels} = top_right_available ? top_right_entry : '0;
    assign top_left_pixels = top_left_available ? preceding_top_rightmost : '0;

    // Adjacent columns always use different banks. Retirement overwrites only
    // the current column, which cannot be queried again until the next row.
    always_ff @(posedge clk) begin
        if (read_fire && (!column[0] || have_right)) read_even <= even_columns[even_address];
        else if (retire_fire && !column[0]) even_columns[pair_address] <= {retire_metadata, retire_bottom_pixels};
    end

    always_ff @(posedge clk) begin
        if (read_fire && (column[0] || have_right)) read_odd <= odd_columns[pair_address];
        else if (retire_fire && column[0]) odd_columns[pair_address] <= {retire_metadata, retire_bottom_pixels};
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            phase <= REQUEST;
            column <= 0;
            have_above <= 0;
            slice_active <= 0;
        end else case (phase)
            REQUEST: begin
                if (slice_start_valid) begin
                    column <= 0;
                    have_above <= 0;
                    slice_active <= 1;
                end else if (request_valid && request_ready) begin
                    phase <= RESPONSE;
                end
            end
            RESPONSE: if (response_ready) begin
                if (have_above)
                    preceding_top_rightmost <= {top_entry[255:248], top_entry[191:184], top_entry[127:120]};
                phase <= RETIRE;
            end
            RETIRE: if (retire_valid) begin
                if (!have_right) begin
                    column <= 0;
                    have_above <= 1;
                end else begin
                    column <= column + 1'b1;
                end
                phase <= REQUEST;
            end
            default: phase <= REQUEST;
        endcase
    end
endmodule
