`timescale 1ns/1ps

// SCU200 compressed-input endpoint for the fixed-mode AV1 encoder.
module prores_av1_fixed_axi #(
    parameter string CDF_FILE = "fixed-cdfs.hex",
    parameter bit FULL_PICTURE = 0,
    parameter bit PARALLEL_TILES = 0,
    parameter bit WINDOW_MEMORY = 0,
    parameter bit PACKED_ROWS = 0,
    parameter bit DUAL_SOURCE = 0,
    parameter bit OVERLAP_INTER_PLANES = 0,
    parameter bit NO_FLUSH_FAST_PATH = 0,
    parameter bit RETIRE_NO_FLUSH_AT_COMMIT = 0,
    parameter bit REUSE_BASE_SIGN_RECORD = 0,
    parameter bit RETIME_WORD_DECODER = 0,
    parameter int FULL_TILE_ADDRESS_WIDTH = 16,
    parameter int COEFF_BLOCK_SLOTS = 2
) (
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 clk CLK",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME clk, ASSOCIATED_BUSIF M_AXI, ASSOCIATED_RESET reset" *)
    input logic clk,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 reset RST",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME reset, POLARITY ACTIVE_HIGH" *)
    input logic reset,
    input logic soft_reset,
    output logic soft_reset_done,

    input logic in_valid, in_last,
    input logic [287:0] in_data,
    output logic in_ready,
    output logic byte_valid,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, keyframe, error,

    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARVALID" *)
    output logic arvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARREADY" *)
    input logic arready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARADDR",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME M_AXI, PROTOCOL AXI4, ADDR_WIDTH 64, DATA_WIDTH 256, NUM_READ_OUTSTANDING 4, NUM_WRITE_OUTSTANDING 4, MAX_BURST_LENGTH 4, SUPPORTS_NARROW_BURST 0" *)
    output logic [63:0] araddr,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARLEN" *)
    output logic [7:0] arlen,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARSIZE" *)
    output logic [2:0] arsize,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARBURST" *)
    output logic [1:0] arburst,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RVALID" *)
    input logic rvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RREADY" *)
    output logic rready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RDATA" *)
    input logic [255:0] rdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RRESP" *)
    input logic [1:0] rresp,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI RLAST" *)
    input logic rlast,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI AWVALID" *)
    output logic awvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI AWREADY" *)
    input logic awready,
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
    input logic wready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI WDATA" *)
    output logic [255:0] wdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI WSTRB" *)
    output logic [31:0] wstrb,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI WLAST" *)
    output logic wlast,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI BVALID" *)
    input logic bvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI BREADY" *)
    output logic bready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI BRESP" *)
    input logic [1:0] bresp
);
    logic pixel_valid, pixel_ready, source_valid, source_good, source_ready, capture_open;
    logic store_capture_open, store_pixel_ready, ingress_source_good, staged_source_valid, staged_source_ready;
    logic ingress_pixel_valid, ingress_pixel_ready, ingress_source_valid, ingress_source_ready;
    logic [55:0] ingress_pixel;
    logic [1:0] pixel_plane;
    logic [10:0] pixel_x, pixel_y;
    logic [31:0] pixel_data;
    logic read_valid, read_ready, response_valid, response_error, response_ready;
    logic write_valid, write_flush, read_invalidate, write_ready, write_idle, memory_error;
    logic [63:0] read_address, write_address;
    logic [31:0] response_word, write_word;
    logic [127:0] response_source_pixels, response_reference_pixels;
    logic result_valid, result_good;
    logic [63:0] source_base, reference_base, reconstruction_base;
    logic [63:0] prepared_source_base;
    logic reference_valid;
    wire pipeline_reset = reset || soft_reset;
    logic codec_memory_drained, capture_memory_drained, frame_writes_idle;
    logic [1:0] lane_awvalid, lane_awready, lane_wvalid, lane_wready, lane_wlast, lane_bvalid, lane_bready;
    logic [1:0][63:0] lane_awaddr;
    logic [1:0][7:0] lane_awlen;
    logic [1:0][255:0] lane_wdata;
    logic [1:0][31:0] lane_wstrb;
    logic [1:0][1:0] lane_bresp;

    localparam int WIDTH = FULL_PICTURE ? 1920 : 128;
    localparam int VISIBLE_HEIGHT = FULL_PICTURE ? 1080 : 64;
    localparam int CODED_HEIGHT = FULL_PICTURE ? 1088 : VISIBLE_HEIGHT;

    if (FULL_PICTURE && FULL_TILE_ADDRESS_WIDTH != 16 && FULL_TILE_ADDRESS_WIDTH != 17)
        initial $fatal(1, "full-picture AV1 tiles require a 16- or 17-bit buffer address");

    // Both geometries use the same fixed Q index and factors as the
    // simulation at Q=96, with 8-bit YUV and no plane quantizer deltas.
    prores_av1_fixed_ingress #(.X(FULL_PICTURE ? 0 : 864), .Y(FULL_PICTURE ? 0 : 480),
        .WIDTH(WIDTH), .HEIGHT(VISIBLE_HEIGHT), .CODED_HEIGHT(CODED_HEIGHT),
        .RETIME_WORD_DECODER(RETIME_WORD_DECODER)) ingress (
        .clk, .reset(pipeline_reset), .in_valid, .in_last, .in_data, .in_ready, .capture_open,
        .pixel_valid(ingress_pixel_valid), .pixel_ready(ingress_pixel_ready),
        .pixel_plane(ingress_pixel[55:54]), .pixel_x(ingress_pixel[53:43]),
        .pixel_y(ingress_pixel[42:32]), .pixel_data(ingress_pixel[31:0]),
        .source_valid(ingress_source_valid), .source_good(ingress_source_good), .source_ready(ingress_source_ready)
    );
    prores_av1_source_buffer source_buffer (
        .clk, .reset(pipeline_reset), .in_valid(ingress_pixel_valid), .in_ready(ingress_pixel_ready),
        .in_word(ingress_pixel), .out_valid(pixel_valid), .out_ready(pixel_ready),
        .out_word({pixel_plane,pixel_x,pixel_y,pixel_data}),
        .frame_in_valid(ingress_source_valid), .frame_in_ready(ingress_source_ready),
        .frame_out_valid(staged_source_valid), .frame_out_ready(staged_source_ready)
    );
    av1_fixed_picture_encoder #(.WIDTH(WIDTH), .HEIGHT(CODED_HEIGHT), .RENDER_HEIGHT(VISIBLE_HEIGHT),
        .TILE_SPLIT(FULL_PICTURE ? 1024 : 64), .Y_PITCH(FULL_PICTURE ? 2048 : 128),
        .C_PITCH(FULL_PICTURE ? 1024 : 64), .SLOT_STRIDE(FULL_PICTURE ? 4*1024*1024 : 16384),
        .TILE_ADDRESS_WIDTH(FULL_PICTURE ? FULL_TILE_ADDRESS_WIDTH : 13),
        .CDF_FILE(CDF_FILE), .PACKED_ULTRARAM(1),
        .PARALLEL_TILES(PARALLEL_TILES), .PACKED_ROWS(PACKED_ROWS), .PREFENCED_SOURCE(DUAL_SOURCE),
        .OVERLAP_INTER_PLANES(OVERLAP_INTER_PLANES), .NO_FLUSH_FAST_PATH(NO_FLUSH_FAST_PATH),
        .RETIRE_NO_FLUSH_AT_COMMIT(RETIRE_NO_FLUSH_AT_COMMIT),
        .REUSE_BASE_SIGN_RECORD(REUSE_BASE_SIGN_RECORD), .COEFF_BLOCK_SLOTS(COEFF_BLOCK_SLOTS)) codec (
        .clk, .reset(pipeline_reset), .pixel_valid(pixel_valid && !DUAL_SOURCE),
        .pixel_ready(store_pixel_ready), .pixel_plane, .pixel_x, .pixel_y,
        .pixel_data, .source_valid, .source_good, .source_ready,
        .capture_open(store_capture_open), .prepared_source_base,
        .round_dc(15'd43), .round_ac(15'd52), .quant_dc(15'd753), .quant_ac(15'd630),
        .dequant_dc(15'd87), .dequant_ac(15'd104),
        .read_valid, .read_ready, .read_address, .response_valid, .response_error, .response_ready,
        .response_word, .response_source_pixels, .response_reference_pixels,
        .write_valid, .write_flush, .read_invalidate, .write_ready, .write_idle,
        .memory_error, .write_address, .write_word,
        .byte_valid, .byte_last, .byte_keyframe(keyframe), .byte_ready, .byte_data,
        .result_valid, .result_good, .result_ready(1'b1),
        .source_base, .reference_base, .reconstruction_base, .reference_valid
    );
    if (WINDOW_MEMORY) begin : windowed
        initial if (!FULL_PICTURE) $fatal(1, "window memory requires full-picture geometry");
        av1_windowed_word_ddr #(.PACKED_ROWS(PACKED_ROWS), .EXTERNAL_SOURCE(DUAL_SOURCE)) memory (
            .clk, .reset, .soft_reset, .soft_reset_done(codec_memory_drained), .write_valid, .write_flush,
            .write_ready, .write_idle, .memory_error, .write_address, .write_word,
            .read_valid, .read_invalidate, .read_ready, .read_address,
            .response_valid, .response_ready, .response_word, .response_error,
            .response_source_pixels, .response_reference_pixels,
            .frame_done(result_valid), .source_base, .reference_base, .reconstruction_base,
            .reference_valid, .arvalid, .arready, .araddr, .arlen, .rvalid, .rready, .rdata, .rresp, .rlast,
            .awvalid(lane_awvalid[1]), .awready(lane_awready[1]), .awaddr(lane_awaddr[1]), .awlen(lane_awlen[1]),
            .wvalid(lane_wvalid[1]), .wready(lane_wready[1]), .wdata(lane_wdata[1]),
            .wstrb(lane_wstrb[1]), .wlast(lane_wlast[1]),
            .bvalid(lane_bvalid[1]), .bready(lane_bready[1]), .bresp(lane_bresp[1])
        );
    end else begin : word_store
        initial if (PACKED_ROWS) $fatal(1, "packed rows require window memory");
        assign {response_source_pixels, response_reference_pixels} = '0;
        pitched_word_ddr #(.WRITE_GATHER_LINES(4), .READ_BURST_BEATS(4)) memory (
            .clk, .reset, .soft_reset, .soft_reset_done(codec_memory_drained), .write_valid, .write_flush,
            .write_ready, .write_idle, .write_error(memory_error), .write_address, .write_word,
            .read_valid, .read_invalidate, .read_ready, .read_address,
            .response_valid, .response_ready, .response_word, .response_error,
            .arvalid, .arready, .araddr, .arlen, .rvalid, .rready, .rdata, .rresp, .rlast,
            .awvalid(lane_awvalid[1]), .awready(lane_awready[1]), .awaddr(lane_awaddr[1]), .awlen(lane_awlen[1]),
            .wvalid(lane_wvalid[1]), .wready(lane_wready[1]), .wdata(lane_wdata[1]),
            .wstrb(lane_wstrb[1]), .wlast(lane_wlast[1]),
            .bvalid(lane_bvalid[1]), .bready(lane_bready[1]), .bresp(lane_bresp[1])
        );
    end
    if (DUAL_SOURCE) begin : prefenced_source
        initial if (!WINDOW_MEMORY || !PACKED_ROWS)
            $fatal(1, "dual source requires the full-picture packed window");

        logic capture_write_valid, capture_write_flush, capture_write_ready, capture_write_idle, capture_error;
        logic [63:0] capture_write_address;
        logic [31:0] capture_write_word;
        av1_dual_source_capture capture (
            .clk, .reset(pipeline_reset), .pixel_valid, .pixel_ready, .pixel_plane, .pixel_x, .pixel_y, .pixel_data,
            .frame_valid(staged_source_valid), .frame_good(ingress_source_good), .frame_ready(staged_source_ready),
            .capture_open, .prepared_valid(source_valid), .prepared_ready(source_ready),
            .prepared_good(source_good), .prepared_base(prepared_source_base), .result_valid, .result_good,
            .write_valid(capture_write_valid), .write_flush(capture_write_flush),
            .write_address(capture_write_address), .write_word(capture_write_word),
            .write_ready(capture_write_ready), .write_idle(capture_write_idle), .memory_error(capture_error)
        );
        pitched_word_ddr #(.WRITE_GATHER_LINES(8), .READ_BURST_BEATS(4)) source_memory (
            .clk, .reset, .soft_reset, .soft_reset_done(capture_memory_drained),
            .write_valid(capture_write_valid), .write_flush(capture_write_flush),
            .write_ready(capture_write_ready), .write_idle(capture_write_idle), .write_error(capture_error),
            .write_address(capture_write_address), .write_word(capture_write_word),
            .read_valid(1'b0), .read_invalidate(1'b0), .read_ready(), .read_address(64'd0),
            .response_valid(), .response_ready(1'b0), .response_word(), .response_error(),
            .arvalid(), .arready(1'b0), .araddr(), .arlen(), .rvalid(1'b0), .rready(),
            .rdata(256'd0), .rresp(2'd0), .rlast(1'b0),
            .awvalid(lane_awvalid[0]), .awready(lane_awready[0]), .awaddr(lane_awaddr[0]), .awlen(lane_awlen[0]),
            .wvalid(lane_wvalid[0]), .wready(lane_wready[0]), .wdata(lane_wdata[0]),
            .wstrb(lane_wstrb[0]), .wlast(lane_wlast[0]),
            .bvalid(lane_bvalid[0]), .bready(lane_bready[0]), .bresp(lane_bresp[0])
        );
        av1_frame_write_arbiter frame_writer (
            .clk, .reset, .awvalid(lane_awvalid), .awready(lane_awready),
            .awaddr(lane_awaddr), .awlen(lane_awlen), .wvalid(lane_wvalid), .wready(lane_wready),
            .wdata(lane_wdata), .wstrb(lane_wstrb), .wlast(lane_wlast),
            .bvalid(lane_bvalid), .bready(lane_bready), .bresp(lane_bresp),
            .m_axi_awvalid(awvalid), .m_axi_awready(awready), .m_axi_awaddr(awaddr), .m_axi_awlen(awlen),
            .m_axi_wvalid(wvalid), .m_axi_wready(wready), .m_axi_wdata(wdata), .m_axi_wstrb(wstrb), .m_axi_wlast(wlast),
            .m_axi_bvalid(bvalid), .m_axi_bready(bready), .m_axi_bresp(bresp), .idle(frame_writes_idle)
        );
    end else begin : synchronous_source
        assign source_valid = staged_source_valid;
        assign source_good = ingress_source_good;
        assign staged_source_ready = source_ready;
        assign capture_open = store_capture_open;
        assign pixel_ready = store_pixel_ready;
        assign prepared_source_base = 0;
        assign {awvalid, awaddr, awlen, wvalid, wdata, wstrb, wlast, bready} =
            {lane_awvalid[1],lane_awaddr[1],lane_awlen[1],lane_wvalid[1],lane_wdata[1],
             lane_wstrb[1],lane_wlast[1],lane_bready[1]};
        assign {lane_awready[1], lane_wready[1], lane_bvalid[1], lane_bresp[1]} = {awready, wready, bvalid, bresp};
        assign capture_memory_drained = 1;
        assign frame_writes_idle = 1;
    end
    assign soft_reset_done = codec_memory_drained && capture_memory_drained && frame_writes_idle;
    assign arsize = 3'd5;
    assign awsize = 3'd5;
    assign arburst = 2'b01;
    assign awburst = 2'b01;
    always_ff @(posedge clk) begin
        if (pipeline_reset) error <= 0;
        else if (result_valid && !result_good) error <= 1;
    end
endmodule

module prores_av1_source_buffer (
    input logic clk, reset,
    input logic in_valid,
    output logic in_ready,
    input logic [55:0] in_word,
    output logic out_valid,
    input logic out_ready,
    output logic [55:0] out_word,
    input logic frame_in_valid,
    output logic frame_in_ready,
    output logic frame_out_valid,
    input logic frame_out_ready
);
    logic read_slot, write_slot;
    logic [1:0] occupancy;
    logic [55:0] pixel_words [2];
    wire empty = occupancy == 0;
    wire full = occupancy == 2;
    wire push = in_valid && in_ready;
    wire pop = out_valid && out_ready;
    wire drained = !reset && empty && !in_valid;

    assign in_ready = !reset && !full;
    assign out_valid = !reset && !empty;
    assign out_word = pixel_words[read_slot];
    assign frame_in_ready = drained && frame_out_ready;
    assign frame_out_valid = drained && frame_in_valid;

    // The tail is a free slot whenever the FIFO has credit. It can sample
    // the incoming word unconditionally. Only registered occupancy and the
    // tail pointer enable its data registers. Push commits that word.
    always_ff @(posedge clk) begin
        if (!full)
            pixel_words[write_slot] <= in_word;
        if (reset) begin
            read_slot <= 0;
            write_slot <= 0;
            occupancy <= 0;
        end else begin
            if (push) write_slot <= !write_slot;
            if (pop) read_slot <= !read_slot;
            case ({push, pop})
                2'b10: occupancy <= occupancy + 1'b1;
                2'b01: occupancy <= occupancy - 1'b1;
                default: ;
            endcase
        end
    end
endmodule
