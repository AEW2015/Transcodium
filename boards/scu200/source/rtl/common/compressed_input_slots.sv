`timescale 1ns/1ps
// Two DDR-backed compressed input slots. The scheduler retains host slot
// ownership through host retirement. This adapter retains the stored AU
// through its final codec byte and reports fill only after all AXI writes.
module compressed_input_slots #(
    parameter int CAPACITY_BEATS = 6144,
    parameter logic [63:0] BASE = 64'h80000000,
    parameter logic [63:0] SLOT_STRIDE = 64'h40000,
    parameter int INPUT_WRITE_BURST_BEATS = 1,
    parameter int INPUT_READ_BURST_BEATS = 4,
    parameter int SOURCE_WIDTH = 8
) (
    input logic clk, reset, quiesce,
    output logic storage_idle, read_fault,

    input logic fill_valid, fill_slot,
    output logic fill_ready,
    input logic [31:0] fill_bytes,
    input logic fill_beat_valid, fill_beat_last,
    output logic fill_beat_ready,
    input logic [255:0] fill_beat_data,
    input logic [31:0] fill_beat_keep,
    output logic fill_done, fill_done_slot,
    input logic fill_done_ready,
    output logic [7:0] fill_status,

    input logic source_open_valid, source_open_slot,
    output logic source_open_ready,
    input logic [31:0] source_open_bytes,
    output logic source_valid, source_slot, source_last,
    input logic source_ready,
    output logic [SOURCE_WIDTH-1:0] source_data,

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
        initial $fatal(1, "compressed input slots require aligned, disjoint ranges");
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

    logic filling, writer, reading, reader, was_quiesced;
    logic [1:0] published;
    logic [1:0] command_ready, beat_ready, offered, completed, completion_error, begin_valid;
    logic [1:0] output_valid, output_last, unit_error;
    logic [1:0][SOURCE_WIDTH-1:0] output_data;
    logic [1:0][31:0] packet_bytes;
    logic packed_ready, packed_fault;
    logic command_valid, command_slot;
    logic [31:0] command_bytes;
    wire active = !reset && !quiesce && !read_fault;
    // Each packet buffer latches a one-cycle abort and keeps accepted AXI
    // work alive through the response. After the pulse, its command-ready
    // output becomes an independent proof of its return to IDLE.
    wire abort = quiesce && !was_quiesced;
    wire length_match = source_open_bytes == packet_bytes[source_open_slot];
    wire fill_accept = fill_valid && fill_ready;

    assign storage_idle = !reset && !abort && (&command_ready) && !filling && !reading;
    assign fill_ready = active && !filling && !published[fill_slot] &&
                        (!reading || reader != fill_slot) && command_ready[fill_slot];
    assign fill_beat_ready = active && filling && beat_ready[writer];
    assign fill_done = active && filling && (offered[writer] || completed[writer]);
    assign fill_done_slot = writer;
    assign fill_status = completed[writer] && completion_error[writer] ? STORE_ERROR : 8'd0;
    assign source_open_ready = active && !reading && published[source_open_slot] &&
                               begin_valid[source_open_slot] && length_match;
    if (SOURCE_WIDTH == 288) begin : packed_mode
        logic command_pending;
        logic [31:0] pending_bytes;

        // Reserve the writer at the requester handshake, then start the
        // idle DDR slot from the registered command on the next clock.
        assign command_valid = active && command_pending;
        assign command_slot = writer;
        assign command_bytes = pending_bytes;
        always_ff @(posedge clk) begin
            command_pending <= fill_accept;
            if (fill_accept)
                pending_bytes <= fill_bytes;
        end

        typedef struct packed {
            logic slot, last;
            logic [31:0] keep;
            logic [255:0] data;
        } beat_t;
        beat_t front, skid;
        logic front_valid, skid_valid;
        wire beat_t incoming = {reader, output_last[reader], output_data[reader]};
        wire accept = active && reading && output_valid[reader] && packed_ready;

        // The registered skid occupancy cuts the codec-side ready path
        // back to DDR. Validate the response only after registering it.
        assign packed_ready = !skid_valid;
        assign packed_fault = active && reading && front_valid && front.keep == 0;
        assign source_valid = active && reading && front_valid && !packed_fault;
        assign source_slot = front.slot;
        assign source_last = front.last;
        assign source_data = {front.keep, front.data};

        always_ff @(posedge clk) begin
            if (!active) begin
                front_valid <= 0;
                skid_valid <= 0;
            end else if (!front_valid || (source_valid && source_ready)) begin
                if (skid_valid) begin
                    front <= skid;
                    front_valid <= 1;
                    skid_valid <= 0;
                end else begin
                    front_valid <= accept;
                    if (accept)
                        front <= incoming;
                end
            end else if (accept) begin
                skid <= incoming;
                skid_valid <= 1;
            end
        end
    end else begin : byte_mode
        assign command_valid = fill_accept;
        assign command_slot = fill_slot;
        assign command_bytes = fill_bytes;
        assign packed_ready = 0;
        assign packed_fault = 0;
        assign source_valid = active && reading && output_valid[reader];
        assign source_slot = reader;
        assign source_last = output_last[reader];
        assign source_data = output_data[reader];
    end

    always_ff @(posedge clk) begin
        if (reset) begin
            was_quiesced <= 0;
            published <= 0;
            filling <= 0;
            reading <= 0;
            read_fault <= 0;
        end else begin
            was_quiesced <= quiesce;
            if (quiesce) begin
                published <= 0;
                filling <= 0;
                reading <= 0;
                if (storage_idle) read_fault <= 0;
            end else begin
                if (fill_accept) begin
                    filling <= 1;
                    writer <= fill_slot;
                end
                if (fill_done && fill_done_ready) begin
                    filling <= 0;
                    published[writer] <= offered[writer];
                end
                if (source_open_valid && source_open_ready) begin
                    reading <= 1;
                    reader <= source_open_slot;
                end
                if (source_valid && source_ready && source_last) begin
                    reading <= 0;
                    published[reader] <= 0;
                end
                if (packed_fault || |unit_error ||
                    (source_open_valid && published[source_open_slot] && !length_match))
                    read_fault <= 1;
            end
        end
    end

    for (genvar i=0; i<2; ++i) begin : slots
        logic packet_ready, slot_out_valid, slot_out_ready, slot_out_last;
        logic [255:0] slot_out_data;
        logic [31:0] slot_out_keep;
        packet_ddr_buffer #(
            .CAPACITY_BEATS(CAPACITY_BEATS), .BASE(BASE + 64'(i)*SLOT_STRIDE),
            .WRITE_BURST_BEATS(INPUT_WRITE_BURST_BEATS),
            .READ_BURST_BEATS(INPUT_READ_BURST_BEATS)
        ) storage (
            .clk, .rst(reset), .abort,
            .command_valid(command_valid && command_slot == 1'(i)),
            .command_ready(command_ready[i]), .command_tag(32'd0), .command_bytes, .command_pts(64'd0),
            .in_valid(active && filling && writer == 1'(i) && fill_beat_valid), .in_ready(beat_ready[i]),
            .in_data(fill_beat_data), .in_keep(fill_beat_keep), .in_last(fill_beat_last),
            .packet_valid(offered[i]), .packet_ready, .packet_tag(), .packet_bytes(packet_bytes[i]), .packet_pts(),
            .out_valid(slot_out_valid), .out_ready(slot_out_ready), .out_data(slot_out_data),
            .out_keep(slot_out_keep), .out_last(slot_out_last),
            .completion_valid(completed[i]), .completion_ready(!filling || writer != 1'(i) || fill_done_ready),
            .completion_error(completion_error[i]),
            .arvalid(s_arvalid[i]), .arready(s_arready[i]), .araddr(s_araddr[i]), .arlen(s_arlen[i]),
            .rvalid(s_rvalid[i]), .rready(s_rready[i]), .rdata(s_rdata), .rresp(s_rresp), .rlast(s_rlast),
            .awvalid(s_awvalid[i]), .awready(s_awready[i]), .awaddr(s_awaddr[i]), .awlen(s_awlen[i]),
            .wvalid(s_wvalid[i]), .wready(s_wready[i]), .wdata(s_wdata[i]), .wstrb(s_wstrb[i]), .wlast(s_wlast[i]),
            .bvalid(s_bvalid[i]), .bready(s_bready[i]), .bresp(s_bresp)
        );
        wire open_slot = source_open_valid && source_open_ready && source_open_slot == 1'(i);
        wire slot_reading = active && reading && reader == 1'(i);
        if (SOURCE_WIDTH == 288) begin : forward_beat
            assign begin_valid[i] = offered[i];
            assign packet_ready = open_slot;
            assign slot_out_ready = slot_reading && packed_ready;
            assign output_valid[i] = slot_out_valid;
            assign output_data[i] = {slot_out_keep, slot_out_data};
            assign output_last[i] = slot_out_last;
            assign unit_error[i] = 0;
        end else begin : forward_byte
            packet_codec_ingress serializer (
                .clk, .reset(reset || quiesce), .packet_valid(offered[i]), .packet_ready,
                .packet_bytes(packet_bytes[i]), .packet_tag(32'd0), .packet_pts(64'd0),
                .begin_valid(begin_valid[i]), .begin_ready(open_slot),
                .begin_bytes(), .begin_tag(), .begin_pts(),
                .beat_valid(slot_out_valid), .beat_ready(slot_out_ready), .beat_data(slot_out_data),
                .beat_keep(slot_out_keep), .beat_last(slot_out_last),
                .byte_valid(output_valid[i]), .byte_ready(slot_reading && source_ready),
                .byte_data(output_data[i]), .byte_last(output_last[i]), .unit_error(unit_error[i])
            );
        end
    end

    axi_video_dual memory_mux (.clk, .rst(reset), .*);
endmodule
