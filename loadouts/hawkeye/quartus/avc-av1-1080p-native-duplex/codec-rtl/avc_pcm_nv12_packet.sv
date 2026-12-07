// Decode a preloaded 1080p I_PCM IDR and commit a tightly pitched NV12
// surface only after the compressed reader, decoder and DDR writes retire.
module avc_pcm_nv12_packet #(
    parameter logic [32:0] PACKET_BASE = 33'h102000000,
    parameter logic [32:0] SURFACE0 = 33'h102800000,
    parameter logic [32:0] SURFACE1 = 33'h102c00000
) (
    input  logic clk, rst,
    input  logic cmd_valid, cmd_slot, surface_slot, dual_packet,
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
    logic [7:0] packet_byte, packet_byte_next;
    logic packet_pair, pair_available;
    logic [4:0] next_offset;
    logic [255:0] current_line;
    logic decoder_ready, decoder_done, decoder_retired;
    logic [7:0] decoder_status, final_decode_status;
    logic pixel_valid, pixel_ready, pixel_fire;
    logic [7:0] pixel, pixel_next;
    logic [21:0] pixels;
    logic [6:0] mb_col, mb_row, flush_row;
    logic [8:0] sample_index;
    logic [10:0] fill_line, flush_line;
    logic [4:0] fill_lane, fill_lane_next;
    localparam int BandDepth = 4096;
    logic fill_bank, flush_bank, read_band;
    wire final_band_sample = sample_index == 383 && mb_col == 119;
    logic flush_band, flush_last_luma, flush_last_chroma;
    logic sending, aw_sent, w_sent;
    logic [3:0] pending_b;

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
    assign current_line = input_lines[consumed_lines[2:0]];
    assign next_offset = consumed_bytes[4:0] + 1'b1;
    assign packet_byte = current_line[{consumed_bytes[4:0], 3'd0}+:8];
    assign packet_byte_next = current_line[{next_offset, 3'd0}+:8];
    assign pair_available = packet_valid && !(&consumed_bytes[4:0]) && consumed_bytes + 24'd2 < input_bytes;
    assign packet_fire = packet_valid && packet_ready;

    // The previous band only blocks the last sample of the active band,
    // which is the edge transferring ownership to the DDR writer.
    assign pixel_ready = !rst && state == RUN && (!flush_band || !final_band_sample);
    assign pixel_fire = pixel_valid && pixel_ready;
    assign fill_lane_next = fill_lane + (sample_index[8] ? 5'd2 : 5'd1);
    // The decoder produces Y16x16, Cb8x8, Cr8x8. Each stored line
    // packs two horizontal macroblocks and interleaves chroma lanes.
    always_comb begin
        if (sample_index[8]) begin
            fill_line = 11'd960 + 11'(sample_index[5:3]) * 11'd60 + 11'(mb_col[6:1]);
            fill_lane = {mb_col[0], sample_index[2:0], sample_index[6]};
        end else begin
            fill_line = 11'(sample_index[7:4]) * 11'd60 + 11'(mb_col[6:1]);
            fill_lane = {mb_col[0], sample_index[3:0]};
        end
    end
    assign flush_last_luma = flush_line == (flush_row == 67 ? 11'd479 : 11'd959);
    assign flush_last_chroma = flush_line == (flush_row == 67 ? 11'd1199 : 11'd1439);
    assign awvalid = !rst && sending && !aw_sent;
    assign wvalid = !rst && sending && !w_sent;
    assign wstrb = 32'hffff_ffff;
    assign bready = !rst && pending_b != 0;
    assign write_issue = (awvalid && awready || aw_sent) && (wvalid && wready || w_sent) && sending;
    assign write_retire = bvalid && bready;

    avc_intra_pcm_decode1080 decoder (
        .clk, .reset(rst), .start_valid(decode_started), .start_ready(decoder_ready),
        .byte_valid(packet_valid), .byte_ready(packet_ready), .byte_data(packet_byte), .byte_last(packet_last),
        .byte_pair_available(pair_available), .byte_data_next(packet_byte_next), .byte_pair(packet_pair),
        .pixel_valid, .pixel_ready, .pixel_data(pixel), .pixel_data_next(pixel_next),
        .done_valid(decoder_done), .done_ready(state == RUN), .done_status(decoder_status)
    );

    // One synchronous read/write memory per constant byte lane. No
    // contents reset or read register reset. A full band launches one
    // synchronous line read on the same clock as the DDR write address.
    // The high address bit keeps the reader and writer in separate bands.
    assign read_band = !rst && flush_band && !sending && pending_b < 8;
    for (genvar lane = 0; lane < 32; lane++) begin : band_lane
        (* ramstyle = "M20K, no_rw_check" *) logic [7:0] mem [0:BandDepth-1];
        logic [7:0] read_byte;
        always_ff @(posedge clk) begin
            if (pixel_fire && (fill_lane == 5'(lane) || (packet_pair && fill_lane_next == 5'(lane))))
                mem[{fill_bank, fill_line}] <= fill_lane == 5'(lane) ? pixel : pixel_next;
            if (read_band)
                read_byte <= mem[{flush_bank, flush_line}];
        end
        assign wdata[8*lane +: 8] = read_byte;
    end

`ifndef SYNTHESIS
    // A decoder error can discard an incomplete band. It cannot launch a
    // DDR write until every sample in that band has been filled.
    assert property (@(posedge clk) !(pixel_fire && read_band) || fill_bank != flush_bank);
    assert property (@(posedge clk) !(pixel_fire && final_band_sample && flush_band));
    assert property (@(posedge clk) disable iff (rst)
                     packet_pair |-> pair_available && !packet_last && !sample_index[0] &&
                                 sample_index < 9'd382 && fill_lane < fill_lane_next);
    assert property (@(posedge clk) disable iff (rst) pixel_fire |-> packet_fire);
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
                published_base <= surface_slot ? SURFACE1 : SURFACE0;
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
                consumed_bytes <= consumed_bytes + (packet_pair ? 24'd2 : 24'd1);
                if (&consumed_bytes[4:0] || (packet_pair && (&consumed_bytes[4:1])) || packet_last)
                    consumed_lines <= consumed_lines + 1'b1;
            end

            if (pixel_fire) begin
                pixels <= pixels + (packet_pair ? 22'd2 : 22'd1);
                if (sample_index != 383)
                    sample_index <= sample_index + (packet_pair ? 9'd2 : 9'd1);
                else begin
                    sample_index <= 0;
                    if (mb_col != 119)
                        mb_col <= mb_col + 1'b1;
                    else begin
                        mb_col <= 0;
                        mb_row <= mb_row + 1'b1;
                        flush_row <= mb_row;
                        flush_line <= 0;
                        flush_band <= 1;
                        flush_bank <= fill_bank;
                        fill_bank <= !fill_bank;
                    end
                end
            end
            if (read_band) begin
                if (flush_line < 960)
                    awaddr <= published_base + 33'(flush_row) * 33'd30720 + {17'd0, flush_line, 5'd0};
                else
                    awaddr <= published_base + 33'd2073600 + 33'(flush_row) * 33'd15360 +
                              {17'd0, (flush_line - 11'd960), 5'd0};
                sending <= 1;
                aw_sent <= 0;
                w_sent <= 0;
                if (flush_last_luma)
                    flush_line <= 960;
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
                               pixels != 22'd3133440 ? BAD_SURFACE : 8'd0;
            end
            if (done_valid && done_ready)
                state <= IDLE;
        end
    end
endmodule
