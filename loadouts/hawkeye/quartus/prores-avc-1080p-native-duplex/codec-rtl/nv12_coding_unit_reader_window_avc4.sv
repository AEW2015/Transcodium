// Convert a fenced 1920x1080 NV12 surface into raster coding units. Each
// coding unit is Y16x16, Cb8x8, Cr8x8. Buffer one horizontal pair so each
// 32-byte DDR line is read once. Replicate the final row into coded padding.
module nv12_coding_unit_reader_window_avc4 #(
    parameter int LUMA_PITCH = 1920,
    parameter int CHROMA_PITCH = 1920,
    parameter int READ_WINDOW = 8
) (
    input  logic clk, reset,
    input  logic cmd_valid,
    output logic cmd_ready,
    input  logic [63:0] luma_base, chroma_base,
    output logic arvalid,
    input  logic arready,
    output logic [63:0] araddr,
    input  logic rvalid,
    output logic rready,
    input  logic rlast,
    input  logic [1:0] rresp,
    input  logic [255:0] rdata,
    output logic sample_valid,
    input  logic sample_ready,
    output logic [31:0] sample_data,
    output logic sample_last,
    output logic done_valid,
    input  logic done_ready,
    output logic [1:0] done_status
);
    localparam logic [63:0] LUMA_EXTENT = 1079 * 64'(LUMA_PITCH) + 64'd1920;
    localparam logic [63:0] CHROMA_EXTENT = 539 * 64'(CHROMA_PITCH) + 64'd1920;

    typedef enum logic [1:0] {IDLE, PREFETCH, EMIT, REPORT} state_t;
    state_t state;
    logic [63:0] y_band_base, uv_band_base, y_pair_base, uv_pair_base;
    logic [63:0] next_line_address;
    logic [63:0] staged_address [2];
    logic address_head, address_tail;
    logic [1:0] address_count;
    logic [4:0] planned;
    logic [63:0] next_band_y, next_band_uv, next_pair_y, next_pair_uv;
    logic [64:0] luma_end, chroma_end;
    logic [255:0] lines [24];
    logic [5:0] pair_column;
    logic [6:0] band;
    logic [4:0] offered, retired, emit_line, emit_lane;
    logic [8:0] sample_index;
    logic second_unit, valid_window;
    logic failed, plan_address, issue, receive, retire, bad_reply;
    logic [4:0] offered_next, retired_next;

    initial begin
        if (LUMA_PITCH < 1920 || CHROMA_PITCH < 1920 || LUMA_PITCH % 32 != 0 || CHROMA_PITCH % 32 != 0)
            $error("NV12 row pitches must fit a 1920-byte row and align to 32 bytes");
        if (READ_WINDOW < 1 || READ_WINDOW > 24)
            $error("READ_WINDOW must fit the 24-line coding-unit pair");
    end

    assign luma_end = {1'b0, luma_base} + {1'b0, LUMA_EXTENT};
    assign chroma_end = {1'b0, chroma_base} + {1'b0, CHROMA_EXTENT};
    assign valid_window = luma_base[4:0] == 0 && chroma_base[4:0] == 0 && !luma_end[64] && !chroma_end[64] &&
                          (luma_end <= {1'b0, chroma_base} || chroma_end <= {1'b0, luma_base});
    assign cmd_ready = !reset && state == IDLE;
    assign arvalid = !reset && state == PREFETCH && address_count != 0;
    assign araddr = staged_address[address_head];
    assign rready = !reset && state == PREFETCH && retired < offered;
    assign issue = arvalid && arready;
    assign receive = rvalid && rready;
    assign retire = receive && rlast;
    assign bad_reply = receive && (!rlast || rresp != 0);
    assign offered_next = offered + 5'(issue);
    assign retired_next = retired + 5'(retire);
    // The two-entry queue lets the producer advance from registered
    // occupancy and retire count. The shared AR/R handshakes only update
    // queue bookkeeping and do not select or enable the next row address.
    assign plan_address = state == PREFETCH && !failed && address_count < 2 &&
                          planned < 24 && planned - retired < 5'(READ_WINDOW);
    assign sample_valid = !reset && state == EMIT;
    assign sample_last = sample_valid && band == 67 && pair_column == 59 && second_unit && sample_index == 380;
    assign done_valid = !reset && state == REPORT;
    assign next_band_y = y_band_base + 64'(LUMA_PITCH) * 64'd16;
    assign next_band_uv = uv_band_base + 64'(CHROMA_PITCH) * 64'd8;
    assign next_pair_y = y_pair_base + 64'd32;
    assign next_pair_uv = uv_pair_base + 64'd32;
    assign emit_line = sample_index[8] ? {2'b10, sample_index[5:3]} : {1'b0, sample_index[7:4]};
    assign emit_lane = sample_index[8] ? {second_unit, sample_index[2:0], sample_index[6]} :
                                        {second_unit, sample_index[3:0]};
    for (genvar lane = 0; lane < 4; lane++) begin : pixels
        wire [4:0] offset = emit_lane + (sample_index[8] ? 5'(2*lane) : 5'(lane));
        assign sample_data[8*lane+:8] = lines[emit_line][{offset,3'd0}+:8];
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            done_status <= 0;
            address_count <= 0;
            address_head <= 0;
            address_tail <= 0;
            planned <= 0;
        end else begin
            if (state != PREFETCH) begin
                address_count <= 0;
                address_head <= 0;
                address_tail <= 0;
                planned <= 0;
            end else begin
                if (plan_address) begin
                    staged_address[address_tail] <= next_line_address;
                    address_tail <= !address_tail;
                    planned <= planned + 1'b1;
                end
                if (issue) address_head <= !address_head;
                if (bad_reply)
                    // A visible, stalled AR must complete. Discard a second
                    // queued address that has never been presented on AXI.
                    address_count <= {1'b0, arvalid && !issue};
                else
                    address_count <= address_count + 2'(plan_address) - 2'(issue);
            end
            if (plan_address) begin
                // In band 67, luma row 1079 and chroma row 539 are
                // repeated to fill the final 16- and 8-row coding bands.
                if (planned == 15)
                    next_line_address <= uv_pair_base;
                else if (planned < 15) begin
                    if (band != 67 || planned < 7)
                        next_line_address <= next_line_address + 64'(LUMA_PITCH);
                end else if (band != 67 || planned < 19)
                    next_line_address <= next_line_address + 64'(CHROMA_PITCH);
            end
            case (state)
                IDLE: if (cmd_valid) begin
                    y_band_base <= luma_base;
                    uv_band_base <= chroma_base;
                    y_pair_base <= luma_base;
                    uv_pair_base <= chroma_base;
                    next_line_address <= luma_base;
                    pair_column <= 0;
                    band <= 0;
                    offered <= 0;
                    retired <= 0;
                    failed <= 0;
                    second_unit <= 0;
                    sample_index <= 0;
                    if (valid_window) begin
                        done_status <= 0;
                        state <= PREFETCH;
                    end else begin
                        done_status <= 2'd1;
                        state <= REPORT;
                    end
                end
                PREFETCH: begin
                    offered <= offered_next;
                    retired <= retired_next;
                    if (bad_reply) begin
                        failed <= 1;
                        done_status <= 2'd2;
                    end
                    if (retire && !failed && !bad_reply)
                        lines[retired] <= rdata;
                    if (failed || bad_reply) begin
                        // Keep a stalled AR stable and drain all accepted reads.
                        if (offered_next == retired_next && !(arvalid && !arready))
                            state <= REPORT;
                    end else if (retired_next == 24) begin
                        state <= EMIT;
                    end
                end
                EMIT: if (sample_ready) begin
                    if (sample_index != 380) begin
                        sample_index <= sample_index + 9'd4;
                    end else if (sample_last) begin
                        state <= REPORT;
                    end else begin
                        sample_index <= 0;
                        second_unit <= !second_unit;
                        if (second_unit) begin
                            offered <= 0;
                            retired <= 0;
                            if (pair_column == 59) begin
                                pair_column <= 0;
                                band <= band + 1'b1;
                                y_band_base <= next_band_y;
                                uv_band_base <= next_band_uv;
                                y_pair_base <= next_band_y;
                                uv_pair_base <= next_band_uv;
                                next_line_address <= next_band_y;
                            end else begin
                                pair_column <= pair_column + 1'b1;
                                y_pair_base <= next_pair_y;
                                uv_pair_base <= next_pair_uv;
                                next_line_address <= next_pair_y;
                            end
                            state <= PREFETCH;
                        end
                    end
                end
                REPORT: if (done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
