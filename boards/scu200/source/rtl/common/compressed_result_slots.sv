`timescale 1ns/1ps
// Two DDR-backed result slots. Publish commit only after the complete packet
// and its write responses. The caller retains the host lease through PCIe
// fencing and host retirement.
module compressed_result_slots #(
    parameter int CAPACITY_BEATS = 6144,
    parameter logic [63:0] BASE = 64'h80080000,
    parameter logic [63:0] SLOT_STRIDE = 64'h40000,
    parameter int RESULT_WRITE_BURST_BEATS = 1,
    parameter int RESULT_READ_BURST_BEATS = 1,
    parameter int RESULT_WIDTH = 8
) (
    input logic clk, reset, quiesce,
    output logic storage_idle, protocol_error,

    input logic result_open_valid, result_open_slot,
    output logic result_open_ready,
    input logic [31:0] result_open_tag,
    input logic [63:0] result_open_pts,
    input logic result_valid, result_slot, result_last,
    output logic result_ready,
    input logic [RESULT_WIDTH-1:0] result_data,
    output logic result_commit_valid, result_commit_slot,
    input logic result_commit_ready,
    output logic [7:0] result_commit_status,

    input logic drain_open_valid, drain_open_slot,
    output logic drain_open_ready,
    input logic [31:0] drain_open_bytes,
    output logic [31:0] drain_tag,
    output logic [63:0] drain_pts,
    output logic drain_valid, drain_last,
    input logic drain_ready,
    output logic [255:0] drain_data,
    output logic [31:0] drain_keep,
    output logic drain_done, drain_done_slot,
    input logic drain_done_ready,
    output logic [7:0] drain_status,

    output logic arvalid,
    input logic arready,
    output logic [63:0] araddr,
    output logic [7:0] arlen,
    output wire [2:0] arsize,
    output wire [1:0] arburst,
    input logic rvalid,
    output logic rready,
    input logic [255:0] rdata,
    input logic [1:0] rresp,
    input logic rlast,
    output logic awvalid,
    input logic awready,
    output logic [63:0] awaddr,
    output logic [7:0] awlen,
    output wire [2:0] awsize,
    output wire [1:0] awburst,
    output logic wvalid,
    input logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    output logic wlast,
    input logic bvalid,
    output logic bready,
    input logic [1:0] bresp
);
    localparam logic [7:0] STORE_ERROR = 8'h02;
    if (BASE[11:0] != 0 || SLOT_STRIDE[11:0] != 0 || SLOT_STRIDE < 64'(CAPACITY_BEATS)*32) begin : invalid_layout
        initial $fatal(1, "compressed result slots require aligned, disjoint ranges");
    end

    logic [1:0] s_arvalid, s_arready, s_rvalid, s_rready;
    logic [1:0] s_awvalid, s_awready, s_wvalid, s_wready, s_wlast, s_bvalid, s_bready;
    logic [1:0][63:0] s_araddr, s_awaddr;
    logic [1:0][7:0] s_arlen, s_awlen;
    logic [1:0][255:0] s_wdata;
    logic [1:0][31:0] s_wstrb;
    logic [255:0] s_rdata;
    logic [1:0] s_rresp, s_bresp;
    logic s_rlast;

    logic writing, writer, writing_tail, reading, reader, was_quiesced;
    logic [1:0] published;
    logic [1:0] command_ready, beat_ready, offered, completed, completion_error;
    logic [1:0] out_valid, out_last;
    logic [1:0][255:0] out_data;
    logic [1:0][31:0] out_keep, packet_tag, packet_bytes;
    logic [1:0][63:0] packet_pts;
    logic packed_ready, word_valid, word_last;
    logic [255:0] word_data;
    logic [31:0] word_keep;
    wire active = !reset && !quiesce && !protocol_error;
    wire abort = quiesce && !was_quiesced;
    wire length_match = drain_open_bytes == packet_bytes[drain_open_slot];
    wire drain_metadata_slot = reading ? reader : drain_open_slot;

    assign storage_idle = !reset && !abort && (&command_ready) && !writing && !reading;
    assign result_open_ready = active && !writing && !published[result_open_slot] &&
                               (!reading || reader != result_open_slot) && command_ready[result_open_slot];
    assign result_ready = active && writing && !writing_tail && result_slot == writer && packed_ready;
    assign result_commit_valid = active && writing && writing_tail && (offered[writer] || completed[writer]);
    assign result_commit_slot = writer;
    assign result_commit_status = completed[writer] && completion_error[writer] ? STORE_ERROR : 8'd0;

    assign drain_open_ready = active && !reading && published[drain_open_slot] &&
                              offered[drain_open_slot] && length_match;
    assign drain_tag = packet_tag[drain_metadata_slot];
    assign drain_pts = packet_pts[drain_metadata_slot];
    assign drain_valid = active && reading && out_valid[reader] && out_keep[reader] != 0;
    assign drain_data = out_data[reader];
    assign drain_keep = out_keep[reader];
    assign drain_last = out_last[reader];
    assign drain_done = active && reading && completed[reader];
    assign drain_done_slot = reader;
    assign drain_status = completion_error[reader] ? STORE_ERROR : 8'd0;

    wire packing_valid = active && writing && !writing_tail && result_valid && result_slot == writer;
    wire packing_ready = active && writing && beat_ready[writer];

    if (RESULT_WIDTH == 68) begin : wide_result
        codec_result_pack packer (
            .clk, .reset(reset || quiesce),
            .in_valid(packing_valid), .in_ready(packed_ready),
            .in_data(result_data), .in_last(result_last),
            .out_valid(word_valid), .out_ready(packing_ready),
            .out_data(word_data), .out_keep(word_keep), .out_last(word_last)
        );
    end else if (RESULT_WIDTH == 17) begin : pair_result
        result_pair_packet packer (
            .clk, .reset(reset || quiesce),
            .pair_valid(packing_valid), .pair_ready(packed_ready),
            .pair_data(result_data), .pair_last(result_last),
            .word_valid, .word_ready(packing_ready), .word_data, .word_keep, .word_last
        );
    end else begin : byte_result
        bytes_packet #(.TAG_WIDTH(1)) packer (
            .clk, .reset(reset || quiesce),
            .byte_valid(packing_valid),
            .byte_ready(packed_ready), .byte_data(result_data), .byte_last(result_last), .byte_tag(1'b0),
            .beat_valid(word_valid), .beat_ready(packing_ready),
            .beat_data(word_data), .beat_keep(word_keep), .beat_last(word_last), .beat_tag()
        );
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            was_quiesced <= 0;
            published <= 0;
            writing <= 0;
            writing_tail <= 0;
            reading <= 0;
            protocol_error <= 0;
        end else begin
            was_quiesced <= quiesce;
            if (quiesce) begin
                published <= 0;
                writing <= 0;
                writing_tail <= 0;
                reading <= 0;
                if (storage_idle) protocol_error <= 0;
            end else begin
                if (result_open_valid && result_open_ready) begin
                    writing <= 1;
                    writer <= result_open_slot;
                    writing_tail <= 0;
                end
                if (result_valid && result_ready && result_last) writing_tail <= 1;
                if (result_commit_valid && result_commit_ready) begin
                    writing <= 0;
                    published[writer] <= offered[writer];
                end
                if (drain_open_valid && drain_open_ready) begin
                    reading <= 1;
                    reader <= drain_open_slot;
                end
                if (drain_done && drain_done_ready) begin
                    reading <= 0;
                    published[reader] <= 0;
                end
                if ((result_valid && writing && result_slot != writer) ||
                    (drain_open_valid && published[drain_open_slot] && !length_match))
                    protocol_error <= 1;
            end
        end
    end

    for (genvar i=0; i<2; ++i) begin : slots
        packet_ddr_buffer #(
            .CAPACITY_BEATS(CAPACITY_BEATS), .BASE(BASE + 64'(i)*SLOT_STRIDE), .SIZE_FROM_LAST(1),
            .WRITE_BURST_BEATS(RESULT_WRITE_BURST_BEATS), .READ_BURST_BEATS(RESULT_READ_BURST_BEATS)
        ) storage (
            .clk, .rst(reset), .abort,
            .command_valid(result_open_valid && result_open_ready && result_open_slot == 1'(i)),
            .command_ready(command_ready[i]), .command_tag(result_open_tag), .command_bytes(32'd0),
            .command_pts(result_open_pts),
            .in_valid(active && writing && writer == 1'(i) && word_valid), .in_ready(beat_ready[i]),
            .in_data(word_data), .in_keep(word_keep), .in_last(word_last),
            .packet_valid(offered[i]),
            .packet_ready(drain_open_valid && drain_open_ready && drain_open_slot == 1'(i)),
            .packet_tag(packet_tag[i]), .packet_bytes(packet_bytes[i]), .packet_pts(packet_pts[i]),
            .out_valid(out_valid[i]),
            .out_ready(active && reading && reader == 1'(i) && (drain_ready || out_keep[i] == 0)),
            .out_data(out_data[i]), .out_keep(out_keep[i]), .out_last(out_last[i]),
            .completion_valid(completed[i]),
            .completion_ready(writing && writer == 1'(i) ? result_commit_ready : drain_done_ready),
            .completion_error(completion_error[i]),
            .arvalid(s_arvalid[i]), .arready(s_arready[i]), .araddr(s_araddr[i]), .arlen(s_arlen[i]),
            .rvalid(s_rvalid[i]), .rready(s_rready[i]), .rdata(s_rdata), .rresp(s_rresp), .rlast(s_rlast),
            .awvalid(s_awvalid[i]), .awready(s_awready[i]), .awaddr(s_awaddr[i]), .awlen(s_awlen[i]),
            .wvalid(s_wvalid[i]), .wready(s_wready[i]), .wdata(s_wdata[i]), .wstrb(s_wstrb[i]), .wlast(s_wlast[i]),
            .bvalid(s_bvalid[i]), .bready(s_bready[i]), .bresp(s_bresp)
        );
    end

    axi_video_dual memory_mux (.clk, .rst(reset), .*);
endmodule


// Coalesce variable-width codec transfers into 32-byte DDR words.
module codec_result_pack (
    input logic clk, reset,
    input logic in_valid,
    output logic in_ready,
    input logic [67:0] in_data,
    input logic in_last,
    output logic out_valid,
    input logic out_ready,
    output logic [255:0] out_data,
    output logic [31:0] out_keep,
    output logic out_last
);
    logic [4:0] occupied;
    logic [255:0] partial_word;
    logic tail_pending;
    wire [3:0] count = in_data[67:64];
    wire [5:0] total = {1'b0, occupied} + {2'b0, count};
    wire writable = !out_valid || out_ready;
    wire [63:0] byte_mask = 64'hffff_ffff_ffff_ffff >> ((4'd8 - count) * 8);
    wire [319:0] merged = {64'b0, partial_word} |
                           (320'(in_data[63:0] & byte_mask) << {occupied, 3'b0});
    assign in_ready = !reset && writable && !tail_pending;

    function automatic logic [31:0] keep_mask(input logic [5:0] size);
        return 32'hffff_ffff >> (6'd32 - size);
    endfunction

    always_ff @(posedge clk) begin
        if (reset) begin
            occupied <= 0;
            partial_word <= 0;
            tail_pending <= 0;
            out_valid <= 0;
        end else if (writable) begin
            out_valid <= 0;
            if (tail_pending) begin
                out_valid <= 1;
                out_data <= partial_word;
                out_keep <= keep_mask({1'b0, occupied});
                out_last <= 1;
                occupied <= 0;
                partial_word <= 0;
                tail_pending <= 0;
            end else if (in_valid && in_ready) begin
                if (total >= 32) begin
                    out_valid <= 1;
                    out_data <= merged[255:0];
                    out_keep <= '1;
                    out_last <= in_last && total == 32;
                    occupied <= total[4:0];
                    partial_word <= {192'b0, merged[319:256]};
                    tail_pending <= in_last && total > 32;
                end else if (in_last) begin
                    out_valid <= 1;
                    out_data <= merged[255:0];
                    out_keep <= keep_mask(total);
                    out_last <= 1;
                    occupied <= 0;
                    partial_word <= 0;
                end else begin
                    occupied <= total[4:0];
                    partial_word <= merged[255:0];
                end
            end
        end
    end
endmodule
