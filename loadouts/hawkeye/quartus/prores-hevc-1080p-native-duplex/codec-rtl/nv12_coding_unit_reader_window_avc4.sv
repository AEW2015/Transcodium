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
    logic [63:0] y_address, uv_address;
    logic [64:0] luma_end, chroma_end;
    logic [255:0] lines [24];
    logic [5:0] pair_column;
    logic [6:0] band;
    logic [4:0] offered, retired, emit_line, emit_lane;
    logic [10:0] y_row, uv_row, visible_row;
    logic [8:0] sample_index;
    logic second_unit, read_chroma, valid_window;
    logic failed, address_held, issue, receive, retire, bad_reply;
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
    assign arvalid = !reset && state == PREFETCH && offered < 24 &&
                     (address_held || (!failed && offered - retired < 5'(READ_WINDOW)));
    assign rready = !reset && state == PREFETCH && retired < offered;
    assign issue = arvalid && arready;
    assign receive = rvalid && rready;
    assign retire = receive && rlast;
    assign bad_reply = receive && (!rlast || rresp != 0);
    assign offered_next = offered + 5'(issue);
    assign retired_next = retired + 5'(retire);
    assign sample_valid = !reset && state == EMIT;
    assign sample_last = sample_valid && band == 67 && pair_column == 59 && second_unit && sample_index == 380;
    assign done_valid = !reset && state == REPORT;
    assign read_chroma = offered >= 16;
    assign y_row = {band, offered[3:0]};
    assign uv_row = {1'b0, band, offered[2:0]};
    assign visible_row = read_chroma ? (uv_row > 539 ? 11'd539 : uv_row) : (y_row > 1079 ? 11'd1079 : y_row);
    assign araddr = (read_chroma ? uv_address + 64'(visible_row) * 64'(CHROMA_PITCH) :
                                  y_address + 64'(visible_row) * 64'(LUMA_PITCH)) + {53'd0, pair_column, 5'd0};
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
            address_held <= 0;
        end else begin
            address_held <= arvalid && !arready;
            case (state)
                IDLE: if (cmd_valid) begin
                    y_address <= luma_base;
                    uv_address <= chroma_base;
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
                            end else begin
                                pair_column <= pair_column + 1'b1;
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
