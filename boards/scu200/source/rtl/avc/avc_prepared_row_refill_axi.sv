// Read one visible 1080p I420 macroblock row from a committed, pitched
// source slot. The row cache supplies any neutral bottom padding. This reset
// also resets the AXI transaction path. Codec cancellation drains through
// fetch_ready, leaving any accepted AXI burst live until its terminal beat.
module avc_prepared_row_refill_axi #(
    parameter logic [63:0] SLOT0_BASE = 64'h84000000,
    parameter logic [63:0] SLOT1_BASE = 64'h84c00000
) (
    input  logic clk, reset, soft_reset,
    output logic soft_reset_done,
    input  logic fetch_req_valid,
    output logic fetch_req_ready,
    input  logic fetch_slot,
    input  logic [6:0] fetch_row,
    input  logic [4:0] fetch_y_lines,
    output logic fetch_valid,
    input  logic fetch_ready,
    output logic [31:0] fetch_word,
    output logic fetch_last, fetch_error,
    output logic [63:0] m_axi_araddr,
    output logic [7:0] m_axi_arlen,
    output logic [2:0] m_axi_arsize,
    output logic [1:0] m_axi_arburst,
    output logic m_axi_arvalid,
    input  logic m_axi_arready,
    input  logic [255:0] m_axi_rdata,
    input  logic [1:0] m_axi_rresp,
    input  logic m_axi_rlast, m_axi_rvalid,
    output logic m_axi_rready
);
    localparam int Y_PITCH = 2048, C_PITCH = 1024;
    localparam int U_OFFSET = Y_PITCH * 1088, C_BYTES = C_PITCH * 544;
    localparam int V_OFFSET = U_OFFSET + C_BYTES;
    localparam logic [63:0] SURFACE_BYTES = 64'(V_OFFSET + C_BYTES);
    localparam int Y_LINE_BEATS = 60, C_LINE_BEATS = 30, MAX_BURST_BEATS = 16;

    if (SLOT0_BASE[11:0] != 0 || SLOT1_BASE[11:0] != 0 ||
        SLOT0_BASE > 64'hffffffffffffffff - SURFACE_BYTES ||
        SLOT1_BASE > 64'hffffffffffffffff - SURFACE_BYTES ||
        (SLOT0_BASE < SLOT1_BASE + SURFACE_BYTES && SLOT1_BASE < SLOT0_BASE + SURFACE_BYTES))
        initial $fatal(1, "Expected distinct page-aligned slots for the pitched I420 image");

    typedef enum logic [2:0] {IDLE, ISSUE, RECEIVE, SEND, DRAIN_ERROR, SEND_ERROR} state_t;
    state_t state;
    logic [63:0] line_address, read_address, chroma_address;
    logic [4:0] lines_left, luma_lines;
    logic [5:0] beats_left;
    logic [4:0] burst_left, burst_size;
    logic [1:0] plane;
    logic [255:0] beat;
    logic [2:0] word_index;
    wire [63:0] selected_base = fetch_slot ? SLOT1_BASE : SLOT0_BASE;
    wire good_request = fetch_row < 7'd68 &&
                        fetch_y_lines == (fetch_row == 7'd67 ? 5'd8 : 5'd16);
    wire requested_beat = m_axi_rvalid && m_axi_rready;
    wire read_error = m_axi_rresp != 0 || m_axi_rlast != (burst_left == 1);

    // Every plane starts on a page boundary, and its active line fits
    // within the aligned 2048- or 1024-byte pitch.
    assign burst_size = beats_left > 6'(MAX_BURST_BEATS) ? 5'(MAX_BURST_BEATS) : beats_left[4:0];
    assign soft_reset_done = !reset && state == IDLE;
    assign fetch_req_ready = !reset && !soft_reset && state == IDLE;
    assign fetch_valid = !reset && !soft_reset && (state == SEND || state == SEND_ERROR);
    assign fetch_error = state == SEND_ERROR;
    assign fetch_word = fetch_error ? 32'd0 : beat[32 * word_index +: 32];
    assign fetch_last = fetch_error || (plane == 2 && lines_left == 1 && beats_left == 1 && &word_index);
    assign m_axi_araddr = read_address;
    assign m_axi_arlen = 8'(burst_size) - 8'd1;
    assign m_axi_arsize = 3'd5;
    assign m_axi_arburst = 2'b01;
    assign m_axi_arvalid = !reset && state == ISSUE;
    assign m_axi_rready = !reset && (state == RECEIVE || state == DRAIN_ERROR ||
                                    (soft_reset && state == SEND && burst_left != 0));

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
        end else if (soft_reset) begin
            // An offered AR must remain live even if the codec resets before
            // its handshake. Retire RLAST before releasing the AXI master.
            case (state)
                ISSUE: if (m_axi_arready) state <= DRAIN_ERROR;
                RECEIVE, DRAIN_ERROR: if (requested_beat && m_axi_rlast) state <= IDLE;
                SEND: if (burst_left == 0 || (requested_beat && m_axi_rlast)) state <= IDLE;
                default: state <= IDLE;
            endcase
        end else case (state)
            IDLE: if (fetch_req_valid) begin
                if (!good_request) state <= SEND_ERROR;
                else begin
                    plane <= 0;
                    luma_lines <= fetch_y_lines;
                    lines_left <= fetch_y_lines;
                    beats_left <= 6'(Y_LINE_BEATS);
                    line_address <= selected_base + (64'(fetch_row) << 15);
                    read_address <= selected_base + (64'(fetch_row) << 15);
                    chroma_address <= selected_base + 64'(U_OFFSET) + (64'(fetch_row) << 13);
                    state <= ISSUE;
                end
            end
            ISSUE: if (m_axi_arready) begin
                burst_left <= burst_size;
                state <= RECEIVE;
            end
            RECEIVE: if (requested_beat) begin
                if (read_error) state <= m_axi_rlast ? SEND_ERROR : DRAIN_ERROR;
                else begin
                    beat <= m_axi_rdata;
                    burst_left <= burst_left - 1'b1;
                    word_index <= 0;
                    state <= SEND;
                end
            end
            SEND: if (fetch_ready) begin
                word_index <= word_index + 1'b1;
                if (&word_index) begin
                    if (fetch_last) state <= IDLE;
                    else if (beats_left != 1) begin
                        beats_left <= beats_left - 1'b1;
                        read_address <= read_address + 64'd32;
                        state <= burst_left == 0 ? ISSUE : RECEIVE;
                    end else if (lines_left != 1) begin
                        lines_left <= lines_left - 1'b1;
                        beats_left <= plane == 0 ? 6'(Y_LINE_BEATS) : 6'(C_LINE_BEATS);
                        line_address <= line_address + (plane == 0 ? 64'(Y_PITCH) : 64'(C_PITCH));
                        read_address <= line_address + (plane == 0 ? 64'(Y_PITCH) : 64'(C_PITCH));
                        state <= ISSUE;
                    end else begin
                        plane <= plane + 1'b1;
                        lines_left <= luma_lines >> 1;
                        beats_left <= 6'(C_LINE_BEATS);
                        line_address <= chroma_address;
                        read_address <= chroma_address;
                        chroma_address <= chroma_address + 64'(C_BYTES);
                        state <= ISSUE;
                    end
                end
            end
            DRAIN_ERROR: if (requested_beat && m_axi_rlast) state <= SEND_ERROR;
            SEND_ERROR: if (fetch_ready) state <= IDLE;
            default: state <= IDLE;
        endcase
    end
endmodule
