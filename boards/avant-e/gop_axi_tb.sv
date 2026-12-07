// SPDX-License-Identifier: 0BSD
// Joins the USB command parser and production AXI adapter using two modeled
// UHD surfaces. Independent address, data and response stalls test snapshots.
module gop_axi_tb #(
    parameter bit NATURAL_CODEC = 0, PRORES_CODEC = 0, PRORES_EARLY_SCALE = 0, PRORES_PARALLEL_PASSES = 0, PRORES_DIRECT_SUM = PRORES_PARALLEL_PASSES
) (
    input wire clk, rst, rx_valid,
    output wire rx_ready,
    input wire [31:0] rx_data,
    input wire [3:0] rx_be,
    output wire tx_valid,
    input wire tx_ready,
    output wire [31:0] tx_data,
    output wire tx_last,
    output wire decoded_accept,
    output wire [31:0] decoded_data,
    output wire [1:0] decoded_plane,
    output wire [12:0] decoded_x, decoded_y
);
    wire flush, s_valid, s_last, s_ready, byte_valid, byte_ready, done_valid, done_ready;
    wire [7:0] s_data, byte_data, status;
    wire [159:0] perf;
    wire four_beats;
    localparam bit NATURAL_PIPELINE = NATURAL_CODEC || PRORES_CODEC;
    avant_codec_protocol #(
        .EXTERNAL_CODEC(1), .BURST_CONTROL(!NATURAL_PIPELINE), .PRORES_CODEC(PRORES_CODEC),
        .MAX_INPUT_BYTES(NATURAL_PIPELINE ? 196608 : 65535),
        .RESPONSE_WORDS(NATURAL_PIPELINE ? 4096 : 2048),
        .TIMEOUT_BITS(NATURAL_PIPELINE ? 26 : 24)
    ) protocol (
        .clk, .rst, .rx_valid, .rx_ready, .rx_data, .rx_be, .tx_valid, .tx_ready, .tx_data, .tx_last,
        .memory_ready(1'b1), .memory_status(32'h44520057), .ext_flush(flush),
        .ext_input_valid(s_valid), .ext_input_last(s_last), .ext_input_byte(s_data), .ext_input_ready(s_ready),
        .ext_output_valid(byte_valid), .ext_output_byte(byte_data), .ext_output_ready(byte_ready),
        .ext_done_valid(done_valid), .ext_status(status), .ext_perf(perf), .four_beats, .ext_done_ready(done_ready)
    );
    wire arvalid, arready, awvalid, awready, wvalid, wready, wlast, rready, bready;
    wire [32:0] araddr, awaddr;
    wire [7:0] arlen, awlen;
    wire [255:0] wdata;
    wire [31:0] wstrb;
    wire [2:0] arsize, awsize;
    wire [1:0] arburst, awburst;
    logic bvalid, rvalid, rlast;
    logic [255:0] rdata;
    if (NATURAL_PIPELINE) begin : natural_path
        avant_natural_codec #(.PRORES_CODEC(PRORES_CODEC), .PRORES_EARLY_SCALE(PRORES_EARLY_SCALE),
            .PRORES_DIRECT_SUM(PRORES_DIRECT_SUM), .PRORES_PARALLEL_PASSES(PRORES_PARALLEL_PASSES)) transcoder (
            .clk, .rst, .flush, .s_valid, .s_last, .s_data, .s_ready, .byte_valid, .byte_ready, .byte_data,
            .done_valid, .done_ready, .status, .perf, .decoded_accept, .decoded_data,
            .arvalid, .arready, .araddr, .arlen, .arsize, .arburst, .rvalid, .rlast, .rready, .rresp(2'b0), .rdata,
            .awvalid, .awready, .awaddr, .awlen, .awsize, .awburst, .wvalid, .wready, .wdata, .wstrb, .wlast,
            .bvalid, .bready, .bresp(2'b0)
        );
    end else begin : synthetic_path
    assign decoded_accept = 0;
    assign decoded_data = 0;
    uhd_ddr_transcode #(.BASE0(33'h0), .BASE1(33'h01000000), .WRITE_BURSTS(1), .PROFILE(1)) transcoder (
        .clk, .rst, .flush, .memory_ready(1'b1), .four_beats, .perf, .s_valid, .s_last, .s_data, .s_ready,
        .byte_valid, .byte_last(), .byte_data, .byte_ready, .done_valid, .done_ready, .status,
        .recon_sb(9'd0), .recon_y(), .recon_u(), .recon_v(),
        .decoded_fire(), .scaled_fire(), .decoded_addr(), .decoded_pixels(), .scaled_pixel(),
        .observed_ref_fire(), .observed_ref_wait(), .observed_write_wait(), .observed_ref_sample(),
        .reference_valid(), .committed_bank(), .recovery_required(), .bus_idle(),
        .writes_accepted(), .reads_returned(), .writes_retired(), .commits(),
        .arvalid, .arready, .araddr, .arlen, .arsize, .arburst, .arid(), .arlock(), .arqos(), .arprot(), .aruser(),
        .rvalid, .rlast, .rready, .rresp(2'b0), .rid(7'b0), .rdata,
        .awvalid, .awready, .awaddr, .awlen, .awsize, .awburst, .awid(), .awlock(), .awqos(), .awprot(), .awuser(),
        .wvalid, .wready, .wdata, .wstrb, .wlast, .bvalid, .bready, .bresp(2'b0), .bid(7'b0)
    );
    end

    if (PRORES_DIRECT_SUM) begin : addressed_probe
        assign decoded_plane = natural_path.transcoder.prores_path.codec.video.direct_sum.plane;
        assign decoded_x = natural_path.transcoder.prores_path.codec.video.direct_sum.x;
        assign decoded_y = natural_path.transcoder.prores_path.codec.video.direct_sum.y;
    end else begin : no_addressed_probe
        assign decoded_plane = 0;
        assign decoded_x = 0;
        assign decoded_y = 0;
    end

    localparam int LINES = NATURAL_PIPELINE ? 16*1024*1024 / 32 : 3840 * 2160 * 3 / 2 / 32;
    localparam int READ_BEATS = NATURAL_PIPELINE ? 16 : 4;
    logic [255:0] surface [2*LINES];
    logic [31:0] cycle;
    logic have_aw, have_w;
    int write_line, read_line;
    logic [255:0] write_beat[4];
    logic [31:0] write_strobe[4];
    logic [1:0] write_count, expected_write_last;
    logic [$clog2(READ_BEATS + 1)-1:0] remaining;

    function automatic int line_index(input logic [32:0] addr);
        return (addr[24] ? LINES : 0) + int'(addr[23:5]);
    endfunction
    function automatic logic [255:0] merge_bytes(input logic [255:0] previous, data,
                                                  input logic [31:0] strobe);
        logic [255:0] merged;
        for (int lane = 0; lane < 32; lane++) begin
            merged[8*lane+:8] = strobe[lane] ? data[8*lane+:8] : previous[8*lane+:8];
        end
        return merged;
    endfunction
    assign awready = !have_aw && !bvalid && cycle % 7 != 0;
    assign wready = !have_w && !bvalid && cycle % 5 != 0;
    assign arready = remaining == 0 && !rvalid && cycle % 11 != 0;
    always_ff @(posedge clk) begin
        if (rst) begin
            have_aw <= 0;
            have_w <= 0;
            write_count <= 0;
            bvalid <= 0;
            rvalid <= 0;
            rlast <= 0;
            remaining <= 0;
            cycle <= 0;
        end else begin
            cycle <= cycle + 1'b1;
            if (awvalid && awready) begin
                assert (awaddr[32:25] == 0 && awaddr[4:0] == 0 && int'(awaddr[23:5]) < LINES &&
                        int'(awaddr[23:5]) + int'(awlen) < LINES &&
                        int'(awaddr[11:5]) + int'(awlen) < 128 &&
                        awsize == 5 && awlen < 4 && (NATURAL_PIPELINE || awlen == (four_beats ? 3 : 0)) && awburst == 1);
                write_line <= line_index(awaddr);
                expected_write_last <= awlen[1:0];
                have_aw <= 1;
            end
            if (wvalid && wready) begin
                assert (NATURAL_PIPELINE || wstrb == '1);
                write_beat[write_count] <= wdata;
                write_strobe[write_count] <= wstrb;
                if (wlast) have_w <= 1;
                else write_count <= write_count + 1'b1;
            end
            if (have_aw && have_w && cycle % 3 != 0) begin
                assert (write_count == expected_write_last);
                for (int i=0; i<4; i++) begin
                    if (i <= int'(expected_write_last)) begin
                        surface[write_line+i] <= merge_bytes(surface[write_line+i], write_beat[i], write_strobe[i]);
                    end
                end
                write_count <= 0;
                have_aw <= 0;
                have_w <= 0;
                bvalid <= 1;
            end else if (bvalid && bready) bvalid <= 0;

            if (arvalid && arready) begin
                assert (araddr[32:25] == 0 && araddr[4:0] == 0 && int'(araddr[23:5]) + int'(arlen) < LINES &&
                        arsize == 5 && int'(arlen) < READ_BEATS && arburst == 1);
                read_line <= line_index(araddr);
                remaining <= $bits(remaining)'(arlen) + 1'b1;
            end
            if (rvalid && rready) rvalid <= 0;
            if (remaining != 0 && (!rvalid || rready) && cycle % 5 != 0) begin
                rdata <= surface[read_line];
                rlast <= remaining == 1;
                rvalid <= 1;
                remaining <= remaining - 1'b1;
                read_line <= read_line + 1;
            end
        end
    end
endmodule
