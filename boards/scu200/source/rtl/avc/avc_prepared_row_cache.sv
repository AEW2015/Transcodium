// Two 16-line I420 row banks fed by an already fenced LPDDR source picture.
// Refill consumes the visible Y, Cb, Cr words in plane-raster order. The last
// row is expanded to its coded height before it can be leased to the encoder.
module avc_prepared_row_cache #(
    parameter int WIDTH = 1920,
    parameter int HEIGHT = 1080,
    parameter int TAG_BITS = 32,
    localparam int Y_WORDS = WIDTH * 4,
    localparam int C_WORDS = WIDTH,
    localparam int ROW_WORDS = Y_WORDS + 2 * C_WORDS,
    localparam int ROWS = (HEIGHT + 15) / 16,
    localparam int ROW_BITS = $clog2(ROWS + 1),
    localparam int ADDR_BITS = $clog2(ROW_WORDS)
) (
    input  logic clk, reset,
    // start_valid means the source slot has passed complete-picture validation
    // and all source writes are coherent. Its owner retains the slot to report.
    input  logic start_valid,
    output logic start_ready,
    input  logic start_slot,
    input  logic [TAG_BITS-1:0] start_tag,

    output logic fetch_req_valid,
    input  logic fetch_req_ready,
    output logic fetch_slot,
    output logic [ROW_BITS-1:0] fetch_row,
    output logic [4:0] fetch_y_lines,
    input  logic fetch_valid,
    output logic fetch_ready,
    input  logic [31:0] fetch_word,
    input  logic fetch_last, fetch_error,

    // The encoder leases one row and returns it after its final read.
    output logic row_valid,
    input  logic row_ready,
    output logic [ROW_BITS-1:0] row_number,
    input  logic read_valid,
    output logic read_ready,
    input  logic [ADDR_BITS-1:0] read_address,
    output logic read_rsp_valid,
    input  logic read_rsp_ready,
    output logic [31:0] read_rsp_word,
    input  logic row_done_valid,
    output logic row_done_ready,

    // A successful picture is published only after the encoded-output fence.
    input  logic fence_valid, fence_good,
    output logic fence_ready,
    // The encoder must accept any held read response, stop issuing work and
    // drain/suppress tentative output before acknowledging abort_valid.
    input  logic cancel,
    output logic abort_valid,
    input  logic abort_ready,
    output logic report_valid, report_good, report_slot,
    output logic [TAG_BITS-1:0] report_tag,
    input  logic report_ready
);
    localparam int LAST_Y_LINES = HEIGHT - 16 * (ROWS - 1);
    localparam int LAST_Y_WORDS = (WIDTH / 4) * LAST_Y_LINES;
    localparam int LAST_C_WORDS = (WIDTH / 8) * (LAST_Y_LINES / 2);

    if (WIDTH < 16 || WIDTH % 16 != 0 || HEIGHT < 2 || HEIGHT % 2 != 0)
        initial $fatal(1, "Expected progressive 4:2:0 and aligned macroblock width");

    typedef enum logic [1:0] {IDLE, ACTIVE, ABORT, REPORT} picture_state_t;
    typedef enum logic [1:0] {EMPTY, REQUEST, RECEIVE, DRAIN} fetch_state_t;
    picture_state_t picture_state;
    fetch_state_t fetch_state;
    logic [ROW_BITS-1:0] refill_row, encode_row;
    logic [ADDR_BITS-1:0] fill_address;
    logic [ADDR_BITS:0] source_words;
    logic [1:0] sealed;
    logic encode_owns_row, refill_ended, abort_ack;
    logic source_slot, response_bank;
    logic [TAG_BITS-1:0] source_tag;
    logic [1:0][31:0] bank_response;
    logic from_source;
    logic [ADDR_BITS:0] expected_words;

    wire refill_bank = refill_row[0];
    wire encode_bank = encode_row[0];
    wire last_refill = refill_row == ROW_BITS'(ROWS - 1);
    wire req_fire = fetch_req_valid && fetch_req_ready;
    wire data_fire = fetch_valid && fetch_ready;
    wire read_fire = read_valid && read_ready;
    wire fence_fire = fence_valid && fence_ready;
    wire refill_bad = fetch_state == RECEIVE && data_fire &&
                      (fetch_error || fetch_last != (source_words == expected_words - 1'b1));
    wire abort_event = picture_state == ACTIVE && (cancel || refill_bad ||
                       (fence_fire && !fence_good) ||
                       (read_fire && read_address >= ADDR_BITS'(ROW_WORDS)));
    wire fill_write = picture_state == ACTIVE && fetch_state == RECEIVE && !abort_event &&
                      (!from_source || data_fire);

    assign start_ready = !reset && picture_state == IDLE;
    assign fetch_req_valid = !reset && picture_state == ACTIVE && fetch_state == REQUEST;
    assign fetch_slot = source_slot;
    assign fetch_row = refill_row;
    // Chroma rows are half this count for the refill adapter.
    assign fetch_y_lines = last_refill ? 5'(LAST_Y_LINES) : 5'd16;
    assign fetch_ready = !reset && (fetch_state == DRAIN ||
                         (fetch_state == RECEIVE && from_source));
    assign row_valid = !reset && picture_state == ACTIVE && !encode_owns_row &&
                       encode_row < ROW_BITS'(ROWS) && sealed[encode_bank];
    assign row_number = encode_row;
    assign read_ready = !reset && picture_state == ACTIVE && encode_owns_row &&
                        (!read_rsp_valid || read_rsp_ready) && !row_done_valid;
    assign read_rsp_word = bank_response[response_bank];
    assign row_done_ready = !reset && picture_state == ACTIVE && encode_owns_row &&
                            (!read_rsp_valid || read_rsp_ready);
    assign fence_ready = !reset && picture_state == ACTIVE && encode_row == ROW_BITS'(ROWS);
    assign abort_valid = !reset && picture_state == ABORT && !abort_ack;
    assign report_valid = !reset && picture_state == REPORT;
    assign report_slot = source_slot;
    assign report_tag = source_tag;

    always_comb begin
        expected_words = (ADDR_BITS+1)'(ROW_WORDS);
        from_source = 1;
        if (last_refill) begin
            expected_words = (ADDR_BITS+1)'(LAST_Y_WORDS + 2 * LAST_C_WORDS);
            if (fill_address < ADDR_BITS'(Y_WORDS))
                from_source = fill_address < ADDR_BITS'(LAST_Y_WORDS);
            else if (fill_address < ADDR_BITS'(Y_WORDS + C_WORDS))
                from_source = fill_address < ADDR_BITS'(Y_WORDS + LAST_C_WORDS);
            else
                from_source = (ADDR_BITS+1)'(fill_address) <
                              (ADDR_BITS+1)'(Y_WORDS + C_WORDS + LAST_C_WORDS);
        end
    end

    for (genvar bank = 0; bank < 2; bank++) begin : row_ram
        (* ram_style = "block" *) logic [31:0] samples [0:ROW_WORDS-1];
        always_ff @(posedge clk) begin
            if (fill_write && refill_bank == 1'(bank))
                samples[fill_address] <= from_source ? fetch_word : 32'h80808080;
            if (read_fire && !abort_event && encode_bank == 1'(bank))
                bank_response[bank] <= samples[read_address];
        end
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            picture_state <= IDLE;
            fetch_state <= EMPTY;
            sealed <= 0;
            encode_owns_row <= 0;
            read_rsp_valid <= 0;
            abort_ack <= 0;
            report_good <= 0;
        end else begin
            if (read_rsp_valid && read_rsp_ready) read_rsp_valid <= 0;
            if (read_fire && !abort_event) begin
                read_rsp_valid <= 1;
                response_bank <= encode_bank;
            end
            if (abort_event) begin
                picture_state <= ABORT;
                abort_ack <= 0;
                report_good <= 0;
                if (req_fire || (fetch_state == RECEIVE && !refill_ended &&
                    !(data_fire && fetch_last)))
                    fetch_state <= DRAIN;
                else fetch_state <= EMPTY;
            end else case (picture_state)
                IDLE: if (start_valid) begin
                    picture_state <= ACTIVE;
                    source_slot <= start_slot;
                    source_tag <= start_tag;
                    refill_row <= 0;
                    encode_row <= 0;
                    sealed <= 0;
                    encode_owns_row <= 0;
                    report_good <= 0;
                end
                ACTIVE: begin
                    case (fetch_state)
                        EMPTY: if (refill_row < ROW_BITS'(ROWS) && !sealed[refill_bank])
                            fetch_state <= REQUEST;
                        REQUEST: if (req_fire) begin
                            source_words <= 0;
                            fill_address <= 0;
                            refill_ended <= 0;
                            fetch_state <= RECEIVE;
                        end
                        RECEIVE: if (fill_write) begin
                            if (data_fire) begin
                                source_words <= source_words + 1'b1;
                                if (fetch_last) refill_ended <= 1;
                            end
                            fill_address <= fill_address + 1'b1;
                            if (fill_address == ADDR_BITS'(ROW_WORDS - 1)) begin
                                sealed[refill_bank] <= 1;
                                refill_row <= refill_row + 1'b1;
                                fetch_state <= EMPTY;
                            end
                        end
                        default: fetch_state <= EMPTY;
                    endcase
                    if (row_valid && row_ready) encode_owns_row <= 1;
                    if (row_done_valid && row_done_ready) begin
                        encode_owns_row <= 0;
                        sealed[encode_bank] <= 0;
                        encode_row <= encode_row + 1'b1;
                    end
                    if (fence_fire) begin
                        report_good <= 1;
                        picture_state <= REPORT;
                    end
                end
                ABORT: begin
                    if (abort_valid && abort_ready) abort_ack <= 1;
                    if (fetch_state == DRAIN && data_fire && fetch_last) fetch_state <= EMPTY;
                    if (abort_ack && fetch_state == EMPTY && !read_rsp_valid) begin
                        sealed <= 0;
                        encode_owns_row <= 0;
                        picture_state <= REPORT;
                    end
                end
                REPORT: if (report_ready) picture_state <= IDLE;
                default: picture_state <= IDLE;
            endcase
        end
    end
endmodule
