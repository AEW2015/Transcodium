// Convert a fenced 1920x1080 NV12 surface into raster coding units. Each
// coding unit is Y16x16, Cb8x8, Cr8x8. Fill the next horizontal pair while
// emitting the current pair. Replicate the final row into coded padding.
module p4v2_nv12_slice_reader #(
    parameter int START_BAND = 0,
    parameter int END_BAND = 68,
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

    // REGISTER_AR separates the plane/column sum from the downstream AR queue.
    typedef enum logic [2:0] {IDLE, REGISTER_AR, PREFETCH, FILLED, LAST_PAIR, REPORT} state_t;
    state_t state;
    logic [63:0] y_band_address, uv_band_address, uv_column_address;
    logic [10:0] column_offset;
    logic [64:0] luma_end, chroma_end;
    // Row slots 0..23 in each 32-row region. The five-bit row index
    // remains independent of bank selection on both synchronous ports.
    logic [255:0] lines [64];
    logic fill_bank, emitting;
    logic [5:0] pair_column;
    logic [6:0] band;
    logic [4:0] offered, retired;
    logic [8:0] sample_index;
    logic second_unit, valid_window, read_window_open;
    logic failed, address_held, issue, receive, retire, bad_reply;
    logic fault_drained;
    logic [4:0] offered_next, retired_next;

    initial begin
        if (START_BAND < 0 || START_BAND >= END_BAND || END_BAND > 68)
            $error("invalid CTU band window");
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
    assign arvalid = !reset && state == PREFETCH && offered < 24 &&
                     (address_held || (!failed && read_window_open));
    assign rready = !reset && state == PREFETCH && retired < offered;
    assign issue = arvalid && arready;
    assign receive = rvalid && rready;
    assign retire = receive && rlast;
    assign bad_reply = receive && (!rlast || rresp != 0);
    assign offered_next = offered + 5'(issue);
    assign retired_next = retired + 5'(retire);
    wire [4:0] outstanding = offered - retired;
    always_ff @(posedge clk) begin
        if (reset || state == IDLE || state == REGISTER_AR) begin
            read_window_open <= 1'b1;
        end else if (state == PREFETCH) begin
            case ({issue, retire})
                2'b10: read_window_open <= outstanding < 5'(READ_WINDOW-1);
                2'b01: read_window_open <= outstanding <= 5'(READ_WINDOW);
                default: read_window_open <= outstanding < 5'(READ_WINDOW);
            endcase
        end
    end
    assign sample_valid = !reset && emitting;
    assign sample_last = sample_valid && state == LAST_PAIR && second_unit && sample_index == 380;
    assign done_valid = !reset && state == REPORT;
    typedef struct packed {
        logic [4:0] line;
        logic [3:0][4:0] byte_offset;
    } sample_selection_t;
    sample_selection_t selection;

    function automatic sample_selection_t select_sample(input logic [8:0] index, input logic pair_half);
        sample_selection_t decoded;
        decoded.line = index[8] ? {2'b10, index[5:3]} : {1'b0, index[7:4]};
        // A packed index is always a multiple of four. Lane bits occupy
        // zero bits of each source offset, so the selection needs no adder.
        for (int lane = 0; lane < 4; ++lane)
            decoded.byte_offset[lane] = index[8] ? {pair_half, index[2], 2'(lane), index[6]} :
                                                   {pair_half, index[3:2], 2'(lane)};
        return decoded;
    endfunction

    // Prefetch the row that belongs to the selection being registered.
    // FILLED hands row zero to the emitter and switches the fill bank on
    // the same edge. While emitting, every load targets the opposite bank.
    sample_selection_t following_sample;
    logic [255:0] sample_line;
    assign following_sample = select_sample(sample_index + 9'd4, second_unit);
    // Reading the current row again keeps a stalled valid beat stable.
    // Before a handoff, row zero can preload without publishing any samples.
    // Neither RAM port needs the reset tree in its data or enable logic.
    wire [4:0] next_line = !emitting ? 5'd0 :
                           !sample_ready ? selection.line :
                           sample_index != 380 ? following_sample.line : 5'd0;
    wire capture_line = state == PREFETCH && retired < offered && rvalid &&
                        rlast && rresp == 0 && !failed;
    always_ff @(posedge clk) begin
        sample_line <= lines[{fill_bank ^ emitting, next_line}];
        // The private rows are reloaded before the resettable reader publishes
        // a pair. A coincident reset may discard a private precharge.
        if (capture_line)
            lines[{fill_bank, retired}] <= rdata;
    end

    for (genvar lane = 0; lane < 4; lane++) begin : pixels
        assign sample_data[8*lane+:8] = sample_line[{selection.byte_offset[lane],3'd0}+:8];
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            fill_bank <= 0;
            emitting <= 0;
            done_status <= 0;
            address_held <= 0;
            fault_drained <= 0;
        end else begin
            address_held <= arvalid && !arready;
            // Register the terminal fault decision after all accepted reads drain.
            fault_drained <= state == PREFETCH && (failed || bad_reply) &&
                             offered_next == retired_next && !(arvalid && !arready);
            // Finish any previously published pair even if the following
            // prefetch fails. No sample from a failed pair becomes visible.
            if (emitting && sample_ready) begin
                if (sample_index != 380) begin
                    sample_index <= sample_index + 9'd4;
                    selection <= following_sample;
                end else begin
                    sample_index <= 0;
                    second_unit <= !second_unit;
                    selection <= select_sample(9'd0, !second_unit);
                    if (second_unit) emitting <= 0;
                end
            end
            case (state)
                IDLE: if (cmd_valid) begin
                    y_band_address <= luma_base + 64'(START_BAND)*64'd16*64'(LUMA_PITCH);
                    uv_band_address <= chroma_base + 64'(START_BAND)*64'd8*64'(CHROMA_PITCH);
                    column_offset <= 0;
                    pair_column <= 0;
                    band <= 7'(START_BAND);
                    offered <= 0;
                    retired <= 0;
                    failed <= 0;
                    fill_bank <= 0;
                    second_unit <= 0;
                    sample_index <= 0;
                    selection <= select_sample(9'd0, 1'b0);
                    if (valid_window) begin
                        done_status <= 0;
                        state <= REGISTER_AR;
                    end else begin
                        done_status <= 2'd1;
                        state <= REPORT;
                    end
                end
                REGISTER_AR: begin
                    araddr <= y_band_address + 64'(column_offset);
                    uv_column_address <= uv_band_address + 64'(column_offset);
                    state <= PREFETCH;
                end
                PREFETCH: begin
                    // Only advance on accepted AR. Reuse the final visible
                    // row for padded rows in the last coding-unit band.
                    if (issue) begin
                        if (offered == 15)
                            araddr <= uv_column_address;
                        else if (offered < 15 && (band != 67 || offered < 7))
                            araddr <= araddr + 64'(LUMA_PITCH);
                        else if (offered > 15 && offered < 23 && (band != 67 || offered < 19))
                            araddr <= araddr + 64'(CHROMA_PITCH);
                    end
                    offered <= offered_next;
                    retired <= retired_next;
                    if (bad_reply) begin
                        failed <= 1;
                        done_status <= 2'd2;
                    end
                    if (failed || bad_reply) begin
                        // Keep a stalled AR stable and drain all accepted reads.
                        if (fault_drained && !emitting)
                            state <= REPORT;
                    end else if (retired_next == 24) begin
                        state <= FILLED;
                    end
                end
                FILLED: if (!emitting) begin
                    // A complete pair owns this bank until both coding
                    // units are accepted. Only one read group is live.
                    emitting <= 1;
                    fill_bank <= !fill_bank;
                    if (band == 7'(END_BAND-1) && pair_column == 59) begin
                        state <= LAST_PAIR;
                    end else begin
                        offered <= 0;
                        retired <= 0;
                        if (pair_column == 59) begin
                            pair_column <= 0;
                            column_offset <= 0;
                            y_band_address <= y_band_address + 64'd16 * 64'(LUMA_PITCH);
                            uv_band_address <= uv_band_address + 64'd8 * 64'(CHROMA_PITCH);
                            band <= band + 1'b1;
                        end else begin
                            pair_column <= pair_column + 1'b1;
                            column_offset <= column_offset + 11'd32;
                        end
                        state <= REGISTER_AR;
                    end
                end
                LAST_PAIR: if (sample_last && sample_ready) state <= REPORT;
                REPORT: if (done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
