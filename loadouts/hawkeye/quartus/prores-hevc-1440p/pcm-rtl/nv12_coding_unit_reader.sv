// Convert a fenced 4:2:0 surface into raster Y16x16, Cb8x8, Cr8x8 coding units.
// Buffer two interleaved or four planar units so each DDR line is read once.
// Replicate the final visible row into coded padding.
module nv12_coding_unit_reader #(
    parameter int LUMA_PITCH = 1920,
    parameter int CHROMA_PITCH = 1920,
    parameter int WIDTH = 1920,
    parameter int HEIGHT = 1080,
    parameter bit PLANAR_I420 = 0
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
    output logic [7:0] sample_data,
    output logic sample_last,
    output logic done_valid,
    input  logic done_ready,
    output logic [1:0] done_status
);
    localparam int GroupPixels = PLANAR_I420 ? 64 : 32;
    localparam int Groups = WIDTH / GroupPixels;
    localparam int Bands = (HEIGHT + 15) / 16;
    localparam int ColumnBits = (Groups > 1) ? $clog2(Groups) : 1;
    localparam int BandBits = (Bands > 1) ? $clog2(Bands) : 1;
    localparam int RowBits = $clog2(16 * Bands);
    localparam int LineCount = PLANAR_I420 ? 48 : 24;
    localparam int LineBits = $clog2(LineCount);
    localparam int UnitBits = PLANAR_I420 ? 2 : 1;
    localparam int ChromaWidth = PLANAR_I420 ? WIDTH / 2 : WIDTH;
    localparam logic [63:0] LUMA_EXTENT = (64'(HEIGHT) - 1) * 64'(LUMA_PITCH) + 64'(WIDTH);
    localparam logic [63:0] CR_OFFSET = (64'(HEIGHT) / 2) * 64'(CHROMA_PITCH);
    localparam logic [63:0] CHROMA_EXTENT = (64'(HEIGHT) / 2 - 1) * 64'(CHROMA_PITCH) + 64'(ChromaWidth) +
                                           (PLANAR_I420 ? CR_OFFSET : 0);

    typedef enum logic [2:0] {IDLE, ADDRESS, RESPONSE, EMIT, DRAIN, REPORT} state_t;
    state_t state;
    logic [63:0] y_address, uv_address;
    logic [64:0] luma_end, chroma_end;
    logic [255:0] lines [LineCount];
    logic [ColumnBits-1:0] group_column;
    logic [BandBits-1:0] band;
    logic [LineBits-1:0] read_line, emit_line;
    logic [4:0] emit_lane;
    logic [RowBits-1:0] y_row, uv_row, visible_row;
    logic [8:0] sample_index;
    logic [UnitBits-1:0] unit;
    logic read_chroma, read_cr, valid_window;
    wire last_unit = &unit;
    wire [63:0] luma_column_offset = PLANAR_I420 ? (64'(group_column) << 6) + (64'(read_line[0]) << 5) :
                                                   (64'(group_column) << 5);

    initial begin
        if (WIDTH < GroupPixels || WIDTH % GroupPixels != 0 || HEIGHT < 16 || HEIGHT % 2 != 0 ||
            LUMA_PITCH < WIDTH || CHROMA_PITCH < ChromaWidth || LUMA_PITCH % 32 != 0 || CHROMA_PITCH % 32 != 0)
            $error("4:2:0 row pitches and geometry must fit the aligned coding-unit reader");
    end

    assign luma_end = {1'b0, luma_base} + {1'b0, LUMA_EXTENT};
    assign chroma_end = {1'b0, chroma_base} + {1'b0, CHROMA_EXTENT};
    assign valid_window = luma_base[4:0] == 0 && chroma_base[4:0] == 0 && !luma_end[64] && !chroma_end[64] &&
                          (luma_end <= {1'b0, chroma_base} || chroma_end <= {1'b0, luma_base});
    assign cmd_ready = !reset && state == IDLE;
    assign arvalid = !reset && state == ADDRESS;
    assign rready = !reset && (state == RESPONSE || state == DRAIN);
    assign sample_valid = !reset && state == EMIT;
    assign sample_last = sample_valid && band == BandBits'(Bands - 1) && group_column == ColumnBits'(Groups - 1) &&
                         last_unit && sample_index == 383;
    assign done_valid = !reset && state == REPORT;
    assign read_chroma = read_line >= LineBits'(PLANAR_I420 ? 32 : 16);
    assign read_cr = PLANAR_I420 && read_line >= LineBits'(40);
    if (PLANAR_I420) begin : planar
        assign y_row = (RowBits'(band) << 4) | RowBits'(read_line[4:1]);
        assign emit_line = sample_index[8] ? LineBits'(sample_index[6] ? 40 : 32) + LineBits'(sample_index[5:3]) :
                                             {1'b0, sample_index[7:4], unit[1]};
        assign emit_lane = sample_index[8] ? {unit, sample_index[2:0]} : {unit[0], sample_index[3:0]};
    end else begin : interleaved
        assign y_row = (RowBits'(band) << 4) | RowBits'(read_line[3:0]);
        assign emit_line = sample_index[8] ? {2'b10, sample_index[5:3]} : {1'b0, sample_index[7:4]};
        assign emit_lane = sample_index[8] ? {unit[0], sample_index[2:0], sample_index[6]} :
                                            {unit[0], sample_index[3:0]};
    end
    assign uv_row = (RowBits'(band) << 3) | RowBits'(read_line[2:0]);
    assign visible_row = read_chroma ? (uv_row > RowBits'(HEIGHT/2 - 1) ? RowBits'(HEIGHT/2 - 1) : uv_row) :
                                       (y_row > RowBits'(HEIGHT - 1) ? RowBits'(HEIGHT - 1) : y_row);
    assign araddr = read_chroma ? uv_address + (read_cr ? CR_OFFSET : 0) +
                                         64'(visible_row) * 64'(CHROMA_PITCH) + (64'(group_column) << 5) :
                                  y_address + 64'(visible_row) * 64'(LUMA_PITCH) + luma_column_offset;
    assign sample_data = lines[emit_line][{emit_lane,3'd0}+:8];

    always_ff @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            done_status <= 0;
        end else begin
            case (state)
                IDLE: if (cmd_valid) begin
                    y_address <= luma_base;
                    uv_address <= chroma_base;
                    group_column <= 0;
                    band <= 0;
                    read_line <= 0;
                    unit <= 0;
                    sample_index <= 0;
                    if (valid_window) begin
                        done_status <= 0;
                        state <= ADDRESS;
                    end else begin
                        done_status <= 2'd1;
                        state <= REPORT;
                    end
                end
                ADDRESS: if (arready) state <= RESPONSE;
                RESPONSE: if (rvalid) begin
                    if (rresp != 0 || !rlast) begin
                        done_status <= 2'd2;
                        state <= rlast ? REPORT : DRAIN;
                    end else begin
                        lines[read_line] <= rdata;
                        if (read_line == LineBits'(LineCount - 1)) begin
                            state <= EMIT;
                        end else begin
                            read_line <= read_line + 1'b1;
                            state <= ADDRESS;
                        end
                    end
                end
                DRAIN: if (rvalid && rlast) state <= REPORT;
                EMIT: if (sample_ready) begin
                    if (sample_index != 383) begin
                        sample_index <= sample_index + 1'b1;
                    end else if (sample_last) begin
                        state <= REPORT;
                    end else begin
                        sample_index <= 0;
                        unit <= unit + 1'b1;
                        if (last_unit) begin
                            read_line <= 0;
                            if (group_column == ColumnBits'(Groups - 1)) begin
                                group_column <= 0;
                                band <= band + 1'b1;
                            end else begin
                                group_column <= group_column + 1'b1;
                            end
                            state <= ADDRESS;
                        end
                    end
                end
                REPORT: if (done_ready) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
