// Decode a preloaded I_PCM IDR and commit a tightly pitched 4:2:0
// surface only after the compressed reader, decoder and DDR writes retire.
module avc_pcm_nv12_packet #(
    parameter logic [32:0] PACKET_BASE = 33'h102000000,
    parameter logic [32:0] SURFACE0 = 33'h102800000,
    parameter logic [32:0] SURFACE1 = 33'h102c00000,
    parameter int WIDTH = 1920,
    parameter int HEIGHT = 1080,
    parameter bit PLANAR_I420 = 0,
    parameter bit OVERLAP_BANDS = 0
) (
    input  logic clk, rst,
    input  logic cmd_valid, cmd_slot, dual_packet,
    output logic cmd_ready,
    input  logic [23:0] cmd_bytes,
    output logic decode_started,
    output logic done_valid,
    input  logic done_ready,
    output logic [7:0] done_status,
    output logic surface_valid,
    output logic [32:0] published_base,
    output logic awvalid, wvalid, bready,
    input  logic awready, wready, bvalid,
    output logic [32:0] awaddr,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input  logic [1:0] bresp,
    output logic arvalid, rready,
    input  logic arready, rvalid, rlast,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    input  logic [1:0] rresp,
    input  logic [255:0] rdata
);
    localparam int ReadWindow = 8;
    localparam int MbCols = WIDTH / 16;
    localparam int MbRows = (HEIGHT + 15) / 16;
    localparam int MbColBits = $clog2(MbCols);
    localparam int MbRowBits = $clog2(MbRows + 1);
    localparam int CodedSamples = MbCols * MbRows * 384;
    localparam int CountBits = $clog2(CodedSamples + 1);
    localparam int LumaBytes = WIDTH * HEIGHT;
    localparam int ChromaBytes = LumaBytes / 4;
    localparam int LumaLines = WIDTH / 32;
    localparam int ChromaLines = PLANAR_I420 ? WIDTH / 64 : LumaLines;
    localparam int YBand = 16 * LumaLines;
    localparam int UvBand = 8 * ChromaLines;
    localparam int VStart = YBand + UvBand;
    localparam int BandLines = YBand + 8 * LumaLines;
    localparam int LineBits = $clog2(BandLines);
    localparam int BottomRows = HEIGHT - (MbRows - 1) * 16;
    localparam logic [7:0] BAD_DDR = 8'hef, BAD_SURFACE = 8'hee;
    typedef enum logic [1:0] {IDLE, RUN, REPORT} state_t;
    state_t state;

    logic [32:0] input_base;
    logic [23:0] input_bytes, consumed_bytes;
    logic [18:0] offered, returned, consumed_lines;
    logic [255:0] input_lines [ReadWindow];
    logic read_fault, write_fault;
    logic write_retire, write_issue;
    logic packet_valid, packet_ready, packet_last, packet_fire;
    logic [7:0] packet_byte;
    logic decoder_ready, decoder_done, decoder_retired;
    logic [7:0] decoder_status, final_decode_status;
    logic pixel_valid, pixel_ready, pixel_fire;
    logic [7:0] pixel;
    logic [CountBits-1:0] pixels;
    logic [MbColBits-1:0] mb_col;
    logic [MbRowBits-1:0] mb_row, flush_row;
    logic [8:0] sample_index;
    logic [LineBits-1:0] fill_line, flush_line;
    logic [4:0] fill_lane;
    localparam int BankAddressBits = LineBits + int'(OVERLAP_BANDS);
    localparam int BankDepth = OVERLAP_BANDS ? 2 * (1 << LineBits) : BandLines;
    logic [BankAddressBits-1:0] band_write_address, band_read_address;
    logic read_band;
    logic fill_bank, flush_bank;
    logic flush_band, flush_last_luma, flush_last_u, flush_last_chroma;
    logic sending, aw_sent, w_sent;
    logic [3:0] pending_b;

    initial begin
        if (WIDTH < 64 || WIDTH % 64 != 0 || HEIGHT < 16 || HEIGHT % 2 != 0)
            $error("the band writer requires aligned 4:2:0 rows and even visible height");
        if (SURFACE1 < SURFACE0 + 33'(LumaBytes + 2*ChromaBytes))
            $error("decoded surface slots overlap");
    end

    assign cmd_ready = !rst && state == IDLE && decoder_ready;
    assign decode_started = cmd_ready && cmd_valid;
    assign done_valid = !rst && state == REPORT;
    assign surface_valid = done_valid && done_status == 0;

    assign arvalid = !rst && state == RUN && {offered, 5'd0} < input_bytes &&
                     offered - consumed_lines < 19'(ReadWindow);
    assign araddr = input_base + {9'd0, offered, 5'd0};
    assign arlen = 0;
    assign rready = !rst && state == RUN && returned < offered;
    assign packet_valid = !rst && state == RUN && consumed_lines < returned && consumed_bytes < input_bytes;
    assign packet_last = packet_valid && consumed_bytes + 1'b1 == input_bytes;
    assign packet_byte = input_lines[consumed_lines[2:0]][{consumed_bytes[4:0], 3'd0}+:8];
    assign packet_fire = packet_valid && packet_ready;

    wire final_band_sample = sample_index == 383 && mb_col == MbColBits'(MbCols - 1);
    assign pixel_ready = !rst && state == RUN && (!flush_band || (OVERLAP_BANDS && !final_band_sample));
    assign pixel_fire = pixel_valid && pixel_ready;
    // The decoder produces Y16x16, Cb8x8, Cr8x8. Each stored line
    // packs two horizontal luma macroblocks. Chroma is packed by phase
    // into one interleaved band or two separately addressed planar bands.
    always_comb begin
        if (sample_index[8]) begin
            if (PLANAR_I420) begin
                fill_line = LineBits'(sample_index[6] ? VStart : YBand) +
                            LineBits'(sample_index[5:3]) * LineBits'(ChromaLines) + (LineBits'(mb_col) >> 2);
                fill_lane = {mb_col[1:0], sample_index[2:0]};
            end else begin
                fill_line = LineBits'(YBand) + LineBits'(sample_index[5:3]) * LineBits'(ChromaLines) +
                            (LineBits'(mb_col) >> 1);
                fill_lane = {mb_col[0], sample_index[2:0], sample_index[6]};
            end
        end else begin
            fill_line = LineBits'(sample_index[7:4]) * LineBits'(LumaLines) + (LineBits'(mb_col) >> 1);
            fill_lane = {mb_col[0], sample_index[3:0]};
        end
    end
    wire bottom = flush_row == MbRowBits'(MbRows - 1);
    wire [LineBits-1:0] visible_uv_end = bottom ? LineBits'((BottomRows / 2) * ChromaLines - 1) :
                                                        LineBits'(UvBand - 1);
    assign flush_last_luma = flush_line == (bottom ? LineBits'(BottomRows * LumaLines - 1) : LineBits'(YBand - 1));
    assign flush_last_u = PLANAR_I420 && flush_line == LineBits'(YBand) + visible_uv_end;
    assign flush_last_chroma = flush_line == LineBits'(PLANAR_I420 ? VStart : YBand) + visible_uv_end;
    assign awvalid = !rst && sending && !aw_sent;
    assign wvalid = !rst && sending && !w_sent;
    assign wstrb = 32'hffff_ffff;
    assign bready = !rst && pending_b != 0;
    assign write_issue = (awvalid && awready || aw_sent) && (wvalid && wready || w_sent) && sending;
    assign write_retire = bvalid && bready;

    avc_intra_pcm_decode1080 #(.FRAME_MBS(MbCols * MbRows)) decoder (
        .clk, .reset(rst), .start_valid(decode_started), .start_ready(decoder_ready),
        .byte_valid(packet_valid), .byte_ready(packet_ready), .byte_data(packet_byte), .byte_last(packet_last),
        .pixel_valid, .pixel_ready, .pixel_data(pixel),
        .done_valid(decoder_done), .done_ready(state == RUN), .done_status(decoder_status)
    );

    // Each byte lane has independent data and enable with shared addresses.
    // The high address bit selects alternating bands when filling and flushing
    // overlap. Each synchronous line read launches on the original AW/W edge.
    assign band_write_address = BankAddressBits'({fill_bank, fill_line});
    assign band_read_address = BankAddressBits'({flush_bank, flush_line});
    assign read_band = !rst && flush_band && !sending && pending_b < 8;
    for (genvar lane = 0; lane < 32; lane++) begin : band_lane
        (* ramstyle = "M20K, no_rw_check" *) logic [7:0] mem [0:BankDepth-1];
        logic [7:0] read_byte;
        always_ff @(posedge clk) begin
            if (pixel_fire && fill_lane == 5'(lane))
                mem[band_write_address] <= pixel;
            if (read_band)
                read_byte <= mem[band_read_address];
        end
        assign wdata[8*lane +: 8] = read_byte;
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk) !(pixel_fire && read_band) || (OVERLAP_BANDS && fill_bank != flush_bank));
    cover property (@(posedge clk) pixel_fire && read_band);
`endif

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= IDLE;
            flush_band <= 0;
            sending <= 0;
            pending_b <= 0;
        end else begin
            if (decode_started) begin
                state <= RUN;
                input_base <= PACKET_BASE + (dual_packet && cmd_slot ? 33'h400000 : 33'd0);
                published_base <= cmd_slot ? SURFACE1 : SURFACE0;
                input_bytes <= cmd_bytes;
                consumed_bytes <= 0;
                offered <= 0;
                returned <= 0;
                consumed_lines <= 0;
                read_fault <= 0;
                write_fault <= 0;
                decoder_retired <= 0;
                pixels <= 0;
                mb_col <= 0;
                mb_row <= 0;
                fill_bank <= 0;
                flush_bank <= 0;
                sample_index <= 0;
            end
            if (arvalid && arready)
                offered <= offered + 1'b1;
            if (rvalid && rready) begin
                if (!rlast || rresp != 0)
                    read_fault <= 1;
                if (rlast) begin
                    input_lines[returned[2:0]] <= rresp == 0 && !read_fault ? rdata : '0;
                    returned <= returned + 1'b1;
                end
            end
            if (packet_fire) begin
                consumed_bytes <= consumed_bytes + 1'b1;
                if (&consumed_bytes[4:0] || packet_last)
                    consumed_lines <= consumed_lines + 1'b1;
            end

            if (pixel_fire) begin
                pixels <= pixels + 1'b1;
                if (sample_index != 383)
                    sample_index <= sample_index + 1'b1;
                else begin
                    sample_index <= 0;
                    if (mb_col != MbColBits'(MbCols - 1))
                        mb_col <= mb_col + 1'b1;
                    else begin
                        mb_col <= 0;
                        mb_row <= mb_row + 1'b1;
                        flush_row <= mb_row;
                        flush_line <= 0;
                        flush_band <= 1;
                        flush_bank <= fill_bank;
                        fill_bank <= OVERLAP_BANDS ? !fill_bank : 1'b0;
                    end
                end
            end
            if (read_band) begin
                if (flush_line < LineBits'(YBand))
                    awaddr <= published_base + 33'(flush_row) * 33'(WIDTH * 16) + (33'(flush_line) << 5);
                else if (PLANAR_I420 && flush_line >= LineBits'(VStart))
                    awaddr <= published_base + 33'(LumaBytes + ChromaBytes) + 33'(flush_row) * 33'(WIDTH * 4) +
                              ((33'(flush_line) - 33'(VStart)) << 5);
                else
                    awaddr <= published_base + 33'(LumaBytes) + 33'(flush_row) * 33'(WIDTH * (PLANAR_I420 ? 4 : 8)) +
                              ((33'(flush_line) - 33'(YBand)) << 5);
                sending <= 1;
                aw_sent <= 0;
                w_sent <= 0;
                if (flush_last_luma)
                    flush_line <= LineBits'(YBand);
                else if (flush_last_u)
                    flush_line <= LineBits'(VStart);
                else if (flush_last_chroma)
                    flush_band <= 0;
                else
                    flush_line <= flush_line + 1'b1;
            end else if (sending) begin
                if (awready) aw_sent <= 1;
                if (wready) w_sent <= 1;
                if (write_issue) sending <= 0;
            end
            case ({write_issue, write_retire})
                2'b10: pending_b <= pending_b + 1'b1;
                2'b01: pending_b <= pending_b - 1'b1;
                default: ;
            endcase
            if (write_retire && bresp != 0)
                write_fault <= 1;

            if (decoder_done && state == RUN) begin
                decoder_retired <= 1;
                final_decode_status <= decoder_status;
            end
            if (state == RUN && decoder_retired && consumed_bytes == input_bytes && returned == offered &&
                !flush_band && !sending && pending_b == 0) begin
                state <= REPORT;
                done_status <= read_fault || write_fault ? BAD_DDR :
                               final_decode_status != 0 ? final_decode_status :
                               pixels != CountBits'(CodedSamples) ? BAD_SURFACE : 8'd0;
            end
            if (done_valid && done_ready)
                state <= IDLE;
        end
    end
endmodule
