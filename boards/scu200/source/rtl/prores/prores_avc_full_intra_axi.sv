`timescale 1ns/1ps

// Decode UHD ProRes, capture the scaled picture in LPDDR, and encode AVC.
// The packet writer owns tentative bytes and returns their memory fence.
module prores_avc_full_intra_axi (
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 clk CLK",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME clk, ASSOCIATED_BUSIF M_AXI, ASSOCIATED_RESET reset" *)
    input  logic clk,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 reset RST",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME reset, POLARITY ACTIVE_HIGH" *)
    input  logic reset,
    input  logic soft_reset,
    output logic soft_reset_done,
    input  logic in_valid, in_last,
    input  logic [287:0] in_data,
    output logic in_ready,

    output logic byte_valid, byte_last, keyframe,
    input  logic byte_ready,
    output logic [7:0] byte_data,
    input  logic output_fence_valid, output_fence_good,
    output logic output_fence_ready,
    output logic error,

    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARVALID" *)
    output logic arvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARREADY" *)
    input  logic arready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARADDR",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME M_AXI, PROTOCOL AXI4, ADDR_WIDTH 64, DATA_WIDTH 256, NUM_READ_OUTSTANDING 1, NUM_WRITE_OUTSTANDING 8, MAX_BURST_LENGTH 16, SUPPORTS_NARROW_BURST 0" *)
    output logic [63:0] araddr,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARLEN" *)
    output logic [7:0] arlen,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARSIZE" *)
    output logic [2:0] arsize,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARBURST" *)
    output logic [1:0] arburst,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RVALID" *)
    input  logic rvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RREADY" *)
    output logic rready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RDATA" *)
    input  logic [255:0] rdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RRESP" *)
    input  logic [1:0] rresp,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RLAST" *)
    input  logic rlast,

    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI AWVALID" *)
    output logic awvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI AWREADY" *)
    input  logic awready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI AWADDR" *)
    output logic [63:0] awaddr,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI AWLEN" *)
    output logic [7:0] awlen,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI AWSIZE" *)
    output logic [2:0] awsize,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI AWBURST" *)
    output logic [1:0] awburst,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI WVALID" *)
    output logic wvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI WREADY" *)
    input  logic wready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI WDATA" *)
    output logic [255:0] wdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI WSTRB" *)
    output logic [31:0] wstrb,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI WLAST" *)
    output logic wlast,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI BVALID" *)
    input  logic bvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI BREADY" *)
    output logic bready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI BRESP" *)
    input  logic [1:0] bresp
);
    localparam logic [63:0] SLOT0_BASE = 64'h84000000;
    localparam logic [63:0] SLOT1_BASE = 64'h84c00000;

    logic capture_open, ingress_ready;
    logic ingress_pixel_valid, ingress_pixel_ready;
    logic [55:0] ingress_pixel;
    logic ingress_frame_valid, ingress_frame_good, ingress_frame_ready;
    logic pixel_valid, pixel_ready;
    logic [1:0] pixel_plane;
    logic [10:0] pixel_x, pixel_y;
    logic [31:0] pixel_data;
    logic frame_valid, frame_ready;

    logic prepared_valid, prepared_good, prepared_ready;
    logic [63:0] prepared_base;
    logic write_valid, write_flush, write_ready, write_idle, write_error;
    logic [63:0] write_address;
    logic [31:0] write_word;

    logic start_valid, start_ready, encode_owned;
    logic encode_report_valid, encode_report_good, encode_report_slot;
    logic packet_started, packet_closed;
    logic result_slot, capture_memory_drained, refill_memory_drained;
    logic abort_valid;

    logic fetch_req_valid, fetch_req_ready, fetch_slot, fetch_valid, fetch_ready;
    logic fetch_last, fetch_error;
    logic [6:0] fetch_row;
    logic [4:0] fetch_y_lines;
    logic [31:0] fetch_word;

    wire pipeline_reset = reset || soft_reset;
    wire accept_input = !pipeline_reset && !error && !packet_closed;
    wire input_fire = in_valid && in_ready;
    wire prepared_slot = prepared_base == SLOT1_BASE;
    wire expected_base = prepared_slot || prepared_base == SLOT0_BASE;
    wire eligible = prepared_good && expected_base && packet_started && packet_closed;
    wire prepared_fire = prepared_valid && prepared_ready;
    wire owned_report_good = encode_report_good && encode_owned && encode_report_slot == result_slot;
    wire bad_source = prepared_valid && !encode_owned && !eligible;

    assign in_ready = accept_input && ingress_ready;
    assign start_valid = prepared_valid && eligible && !encode_owned && !error;
    assign prepared_ready = start_valid ? start_ready : bad_source && !encode_report_valid;
    assign keyframe = 1'b1;
    assign soft_reset_done = capture_memory_drained && refill_memory_drained;

    always_ff @(posedge clk) begin
        if (pipeline_reset) begin
            packet_started <= 0;
            packet_closed <= 0;
            encode_owned <= 0;
            result_slot <= 0;
            error <= 0;
        end else begin
            if (input_fire) begin
                packet_started <= 1;
                if (in_last) packet_closed <= 1;
            end
            if (prepared_fire) begin
                packet_started <= 0;
                packet_closed <= 0;
                if (eligible) begin
                    encode_owned <= 1;
                    result_slot <= prepared_slot;
                end else error <= 1;
            end
            if (encode_report_valid) begin
                encode_owned <= 0;
                if (!owned_report_good) error <= 1;
            end
            if (abort_valid) error <= 1;
        end
    end

    prores_av1_fixed_ingress #(.X(0), .Y(0), .WIDTH(1920), .HEIGHT(1080), .CODED_HEIGHT(1088)) ingress (
        .clk, .reset(pipeline_reset), .in_valid(in_valid && accept_input), .in_last, .in_data,
        .in_ready(ingress_ready), .capture_open,
        .pixel_valid(ingress_pixel_valid), .pixel_ready(ingress_pixel_ready),
        .pixel_plane(ingress_pixel[55:54]), .pixel_x(ingress_pixel[53:43]),
        .pixel_y(ingress_pixel[42:32]), .pixel_data(ingress_pixel[31:0]),
        .source_valid(ingress_frame_valid), .source_good(ingress_frame_good), .source_ready(ingress_frame_ready)
    );

    prores_av1_source_buffer source_buffer (
        .clk, .reset(pipeline_reset), .in_valid(ingress_pixel_valid), .in_ready(ingress_pixel_ready), .in_word(ingress_pixel),
        .out_valid(pixel_valid), .out_ready(pixel_ready), .out_word({pixel_plane, pixel_x, pixel_y, pixel_data}),
        .frame_in_valid(ingress_frame_valid), .frame_in_ready(ingress_frame_ready),
        .frame_out_valid(frame_valid), .frame_out_ready(frame_ready)
    );

    av1_dual_source_capture capture (
        .clk, .reset(pipeline_reset), .pixel_valid, .pixel_plane, .pixel_x, .pixel_y, .pixel_data, .pixel_ready,
        .frame_valid, .frame_good(ingress_frame_good), .frame_ready, .capture_open,
        .prepared_valid, .prepared_good, .prepared_base, .prepared_ready,
        .result_valid(encode_report_valid), .result_good(owned_report_good),
        .write_valid, .write_flush, .write_address, .write_word,
        .write_ready, .write_idle, .memory_error(write_error)
    );

    // Source capture owns only the AXI write channels. The AVC row refill
    // can read the other committed source slot while this writer is active.
    pitched_word_ddr #(.WRITE_GATHER_LINES(8), .READ_BURST_BEATS(4)) source_memory (
        .clk, .reset, .soft_reset, .soft_reset_done(capture_memory_drained),
        .write_valid, .write_flush, .write_address, .write_word, .write_ready, .write_idle, .write_error,
        .read_valid(1'b0), .read_invalidate(1'b0), .read_ready(), .read_address(64'd0),
        .response_valid(), .response_ready(1'b0), .response_word(), .response_error(),
        .arvalid(), .arready(1'b0), .araddr(), .arlen(), .rvalid(1'b0), .rready(),
        .rdata(256'd0), .rresp(2'b00), .rlast(1'b0),
        .awvalid, .awready, .awaddr, .awlen, .wvalid, .wready, .wdata, .wstrb, .wlast,
        .bvalid, .bready, .bresp
    );
    assign awsize = 3'd5;
    assign awburst = 2'b01;

    avc_prepared_row_refill_axi #(.SLOT0_BASE(SLOT0_BASE), .SLOT1_BASE(SLOT1_BASE)) refill (
        .clk, .reset, .soft_reset, .soft_reset_done(refill_memory_drained),
        .fetch_req_valid, .fetch_req_ready, .fetch_slot, .fetch_row, .fetch_y_lines,
        .fetch_valid, .fetch_ready, .fetch_word, .fetch_last, .fetch_error,
        .m_axi_arvalid(arvalid), .m_axi_arready(arready), .m_axi_araddr(araddr), .m_axi_arlen(arlen),
        .m_axi_arsize(arsize), .m_axi_arburst(arburst), .m_axi_rvalid(rvalid), .m_axi_rready(rready),
        .m_axi_rdata(rdata), .m_axi_rresp(rresp), .m_axi_rlast(rlast)
    );

    avc_prepared_full_intra codec (
        .clk, .reset(pipeline_reset), .start_valid, .start_ready, .start_slot(prepared_slot), .start_tag(32'd0),
        .fetch_req_valid, .fetch_req_ready, .fetch_slot, .fetch_row, .fetch_y_lines,
        .fetch_valid, .fetch_ready, .fetch_word, .fetch_last, .fetch_error,
        .byte_valid, .byte_last, .byte_ready, .byte_data,
        .output_fence_valid, .output_fence_good, .output_fence_ready,
        .cancel(1'b0), .abort_valid, .abort_ready(1'b1),
        .report_valid(encode_report_valid), .report_good(encode_report_good), .report_slot(encode_report_slot),
        .report_tag(), .report_ready(1'b1)
    );
endmodule
