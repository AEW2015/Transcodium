`timescale 1ns/1ps

// Natural intra HEVC, scaling and AV1 with a separate AXI port for the two frame slots.
// The DDR port uses 32-byte INCR beats and one ordering ID per direction.
module hevc_natural_scale_encode_axi #(
    parameter logic [63:0] FRAME_BASE = 64'd0,
    parameter int READ_BURST_BEATS = 16,
    parameter int QUEUE_DEPTH = 128,
    parameter bit PROFILE = 0, PRELOAD_CONTEXTS = 1
) (
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 clk CLK",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME clk, ASSOCIATED_BUSIF M_AXI, ASSOCIATED_RESET reset" *)
    input logic clk,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 reset RST",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME reset, POLARITY ACTIVE_HIGH" *)
    input logic reset,
    input logic soft_reset,
    output logic soft_reset_done,
    input logic in_valid,
    output logic in_ready,
    input logic [7:0] in_data,
    input logic in_last,
    output logic byte_valid,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, keyframe, error,
    output logic decoded_accept,
    output logic [31:0] decoded_data,
    output logic scaled_accept,
    output logic [15:0] scaled_data,
    output wire [73:0] perf,

    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARVALID" *)
    output logic arvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARREADY" *)
    input logic arready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARADDR",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME M_AXI, PROTOCOL AXI4, ADDR_WIDTH 64, DATA_WIDTH 256, NUM_READ_OUTSTANDING 1, NUM_WRITE_OUTSTANDING 8, MAX_BURST_LENGTH 32, SUPPORTS_NARROW_BURST 0" *)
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
    assign arsize = 3'd5;
    assign awsize = 3'd5;
    assign arburst = 2'b01;
    assign awburst = 2'b01;

    if (FRAME_BASE[11:0] != 0) begin : invalid_frame_base
        initial $fatal(1, "natural frame store base must be 4 KiB aligned");
    end

    logic pixel_valid, pixel_ready;
    logic decoded_last, info_valid, info_supported;
    logic packet_done, packet_supported, packet_malformed, packet_idr;
    logic picture_reserve, picture_write, accepted_alias;
    logic protocol_error;
    wire pipeline_reset = reset || soft_reset;

    always_ff @(posedge clk) begin
        if (pipeline_reset)
            protocol_error <= 0;
        else if (info_valid && !info_supported)
            protocol_error <= 1;
    end

    logic surface_error, encoder_error;

    assign decoded_accept = pixel_valid && pixel_ready;
    assign error = surface_error || encoder_error || protocol_error;

    hevc_ip_surface_axi #(
        .WIDTH(3840), .HEIGHT(2160), .Y_PITCH(4096), .C_PITCH(2048),
        .SLOT_STRIDE(16*1024*1024), .PACKET_CAPACITY(196608),
        .READ_BURST_BEATS(READ_BURST_BEATS), .QUEUE_DEPTH(QUEUE_DEPTH), .FRAME_BASE(FRAME_BASE),
        .PROFILE(PROFILE), .PRELOAD_CONTEXTS(PRELOAD_CONTEXTS)
    ) decode (
        .clk, .reset, .soft_reset, .soft_reset_done, .in_valid, .in_last, .in_data, .in_ready,
        .info_valid, .info_supported, .info_ready(1'b1),
        .pixel_valid, .pixel_uv(), .pixel_last(decoded_last), .pixel_ready, .pixel_data(decoded_data),
        .packet_done, .packet_supported, .packet_malformed, .packet_idr, .picture_reserve, .picture_write,
        .accepted_alias, .reference_valid(), .reference_bank(), .bus_error(surface_error), .perf,
        .arvalid, .arready, .araddr, .arlen, .rvalid, .rready, .rdata, .rresp, .rlast,
        .awvalid, .awready, .awaddr, .awlen, .wvalid, .wready, .wdata, .wstrb, .wlast, .bvalid, .bready, .bresp
    );

    scale_encode_hd video (
        .clk, .reset(pipeline_reset), .s_valid(pixel_valid), .s_ready(pixel_ready), .s_data(decoded_data),
        .byte_valid, .byte_ready, .byte_data, .byte_last, .keyframe, .error(encoder_error),
        .scaled_accept, .scaled_data
    );
endmodule
