// Store reconstructed macroblock chunks as a fenced planar I420 surface.
// Chunks 0..3 carry 8x8 Y blocks. Chunks 4..7 and 8..11 carry 4x4 Cb and Cr blocks.
module avc_uhd_i420_store #(
    parameter int WIDTH = 3840, HEIGHT = 2160,
    parameter int HANDLE_BITS = 16,
    parameter int FIRST_MB_ROW = 0, MB_ROW_COUNT = HEIGHT / 16
) (
    input logic clk, reset, start_valid,
    output logic start_ready,
    input logic [32:0] surface_base,
    input logic [HANDLE_BITS-1:0] surface_handle,
    input logic chunk_valid,
    output logic chunk_ready,
    input logic [3:0] chunk_index,
    input logic [511:0] chunk_pixels,
    input logic chunk_last, chunk_error,
    output logic awvalid,
    input logic awready,
    output logic [32:0] awaddr,
    output logic wvalid,
    input logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic bvalid,
    output logic bready,
    input logic [1:0] bresp,
    input logic [6:0] bid,
    output logic done_valid,
    input logic done_ready,
    output logic done_error,
    output logic [32:0] done_base,
    output logic [HANDLE_BITS-1:0] done_handle
);
    localparam int MB_COLUMNS = WIDTH / 16, MB_ROWS = HEIGHT / 16;
    localparam int Y_STRIDE = WIDTH / 32, C_STRIDE = WIDTH / 64;
    localparam int Y_LINES = 16 * Y_STRIDE, C_LINES = 8 * C_STRIDE;
    localparam int BAND_LINES = Y_LINES + 2 * C_LINES;
    localparam int Y_BYTES = WIDTH * HEIGHT, C_BYTES = Y_BYTES / 4;
    localparam int FRAME_BYTES = Y_BYTES + 2 * C_BYTES;
    localparam int WRITE_CREDITS = 8;
    typedef logic [$clog2(BAND_LINES)-1:0] band_address_t;
    typedef logic [$clog2(MB_COLUMNS)-1:0] column_t;
    typedef logic [$clog2(MB_ROWS)-1:0] row_t;
    typedef enum logic [1:0] {IDLE, COLLECT, WRITE_BAND, REPORT} state_t;

    state_t state;
    column_t mb_col;
    row_t band_row;
    logic [3:0] expected_chunk, saved_chunk;
    logic [511:0] saved_pixels;
    logic saved_valid;
    logic [2:0] chunk_row, lane;
    logic [3:0] local_row;
    logic luma, end_row;
    band_address_t fill_line, flush_line;
    logic [63:0] row_pixels;
    logic [32:0] y_base, cb_base, cr_base, offer_address;
    logic sending, sent_aw, sent_w, all_offered;
    logic [3:0] pending_b;
    logic pair_accepted, write_retired, write_fault, read_offer;

    initial begin
        if (WIDTH < 64 || WIDTH % 64 != 0 || HEIGHT < 32 || HEIGHT % 16 != 0)
            $fatal(1, "I420 band store requires whole aligned macroblock rows");
        if (FIRST_MB_ROW < 0 || MB_ROW_COUNT < 1 || FIRST_MB_ROW + MB_ROW_COUNT > MB_ROWS)
            $fatal(1, "I420 band store requires a valid macroblock row range");
    end

    assign start_ready = !reset && state == IDLE;
    assign chunk_ready = !reset && state == COLLECT && !saved_valid;
    assign done_valid = !reset && state == REPORT;
    assign luma = saved_chunk < 4;
    assign end_row = chunk_row == (luma ? 3'd7 : 3'd3);
    assign local_row = luma ? {saved_chunk[1], chunk_row} : {1'b0, saved_chunk[1], chunk_row[1:0]};
    assign lane = luma ? {mb_col[0], saved_chunk[0], 1'b0} : {mb_col[1:0], saved_chunk[0]};
    assign row_pixels = luma ? saved_pixels[64 * chunk_row +: 64] :
                             {32'b0, saved_pixels[32 * chunk_row +: 32]};
    assign fill_line = luma ? band_address_t'(int'(local_row) * Y_STRIDE) + (band_address_t'(mb_col) >> 1) :
                             band_address_t'(Y_LINES + (saved_chunk[3] ? C_LINES : 0) + int'(local_row) * C_STRIDE) +
                             (band_address_t'(mb_col) >> 2);

    assign awvalid = !reset && sending && !sent_aw;
    assign wvalid = !reset && sending && !sent_w;
    assign wstrb = '1;
    assign bready = !reset && pending_b != 0;
    assign pair_accepted = sending && (sent_aw || awready) && (sent_w || wready);
    assign write_retired = bvalid && bready;
    assign write_fault = write_retired && (bresp != 0 || bid != 0);
    assign read_offer = state == WRITE_BAND && !all_offered && !done_error && !write_fault &&
                        (!sending || pair_accepted) &&
                        (pending_b < 4'(WRITE_CREDITS - 1) ||
                         (pending_b == 4'(WRITE_CREDITS - 1) && (!pair_accepted || write_retired)));
    always_comb begin
        if (flush_line < band_address_t'(Y_LINES))
            offer_address = y_base + (33'(flush_line) << 5);
        else if (flush_line < band_address_t'(Y_LINES + C_LINES))
            offer_address = cb_base + ((33'(flush_line) - 33'(Y_LINES)) << 5);
        else
            offer_address = cr_base + ((33'(flush_line) - 33'(Y_LINES + C_LINES)) << 5);
    end

    // Each 32-bit RAM lane has one write port. Luma writes two adjacent lanes.
    for (genvar bank = 0; bank < 8; ++bank) begin : lanes
        (* ramstyle = "M20K, no_rw_check" *) logic [31:0] words [0:BAND_LINES-1];
        wire first = lane == 3'(bank);
        wire second = luma && lane + 3'd1 == 3'(bank);
        always_ff @(posedge clk) begin
            if (saved_valid && (first || second))
                words[fill_line] <= first ? row_pixels[31:0] : row_pixels[63:32];
            if (read_offer) wdata[32 * bank +: 32] <= words[flush_line];
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            sending <= 0;
            pending_b <= 0;
            saved_valid <= 0;
            done_error <= 0;
        end else begin
            case ({pair_accepted, write_retired})
                2'b10: pending_b <= pending_b + 1'b1;
                2'b01: pending_b <= pending_b - 1'b1;
                default: ;
            endcase
            if (read_offer) begin
                awaddr <= offer_address;
                {sent_aw, sent_w} <= '0;
                sending <= 1;
                if (flush_line == band_address_t'(BAND_LINES - 1)) all_offered <= 1;
                else flush_line <= flush_line + 1'b1;
            end else if (sending) begin
                if (awready) sent_aw <= 1;
                if (wready) sent_w <= 1;
                if (pair_accepted) sending <= 0;
            end
            if (write_fault) done_error <= 1;

            case (state)
                IDLE: if (start_valid) begin
                    y_base <= surface_base + 33'(FIRST_MB_ROW * 16 * WIDTH);
                    cb_base <= surface_base + 33'(Y_BYTES + FIRST_MB_ROW * 4 * WIDTH);
                    cr_base <= surface_base + 33'(Y_BYTES + C_BYTES + FIRST_MB_ROW * 4 * WIDTH);
                    done_base <= surface_base;
                    done_handle <= surface_handle;
                    {band_row, mb_col, expected_chunk} <= '0;
                    if (surface_base[4:0] != 0 ||
                        34'(surface_base) + 34'(FRAME_BYTES) > (34'd1 << 33)) begin
                        done_error <= 1;
                        state <= REPORT;
                    end else begin
                        done_error <= 0;
                        state <= COLLECT;
                    end
                end
                COLLECT: begin
                    if (chunk_valid && chunk_ready) begin
                        if (chunk_error || chunk_index != expected_chunk || chunk_last != (expected_chunk == 11)) begin
                            done_error <= 1;
                            state <= REPORT;
                        end else begin
                            saved_valid <= 1;
                            saved_chunk <= chunk_index;
                            saved_pixels <= chunk_pixels;
                            chunk_row <= 0;
                        end
                    end
                    if (saved_valid) begin
                        if (!end_row) chunk_row <= chunk_row + 1'b1;
                        else begin
                            saved_valid <= 0;
                            if (expected_chunk != 11) expected_chunk <= expected_chunk + 1'b1;
                            else begin
                                expected_chunk <= 0;
                                if (mb_col != column_t'(MB_COLUMNS - 1)) mb_col <= mb_col + 1'b1;
                                else begin
                                    mb_col <= 0;
                                    flush_line <= 0;
                                    all_offered <= 0;
                                    state <= WRITE_BAND;
                                end
                            end
                        end
                    end
                end
                WRITE_BAND: if (!sending && pending_b == 0 && (all_offered || done_error)) begin
                    if (done_error || band_row == row_t'(MB_ROW_COUNT - 1)) state <= REPORT;
                    else begin
                        band_row <= band_row + 1'b1;
                        y_base <= y_base + 33'(16 * WIDTH);
                        cb_base <= cb_base + 33'(4 * WIDTH);
                        cr_base <= cr_base + 33'(4 * WIDTH);
                        state <= COLLECT;
                    end
                end
                REPORT: if (done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
