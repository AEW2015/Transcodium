`timescale 1ns/1ps

// Progressive UHD ProRes 422 -> HD AV1. Compressed pictures arrive
// over the byte stream. Pitched surfaces remain on the separate AXI port.
module prores_transcode_axi #(
    parameter logic [63:0] FRAME_BASE = 64'h84000000,
    parameter int READ_BURST_BEATS = 16,
    parameter int WRITE_GATHER_LINES = 16,
    parameter int DECODER_LANES = 2,
    parameter bit DIRECT_STREAM = 0,
    parameter bit READ_CLEAR = 1,
    parameter bit EARLY_SCALE = 0,
    parameter bit DIRECT_SUM = 0,
    parameter bit PARALLEL_PASSES = 0,
    parameter bit AVC_PCM_OUTPUT = 0,
    parameter bit AVC_STRIPS = 0,
    parameter bit AVC_WIDE = 0,
    parameter bit TRACE_BLOCK = 0,
    parameter bit TRACE_SLICE = 0,
    parameter bit TRACE_STAGES = 0,
    parameter bit PROFILE_ACTIVITY = 0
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
    input logic [7:0] in_data,
    output logic in_ready,
    output logic picture_committed,
    output logic [3:0] decoder_status_code,
    output logic byte_valid,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, keyframe, error,
    output logic decoded_accept,
    output logic [31:0] decoded_data,
    output logic scaled_accept,
    output logic [15:0] scaled_data,
    output wire [27:0] decoder_diagnostics,
    output wire [415:0] slice_fault,
    output wire [8:0][31:0] stage_trace,
    input logic [5:0] trace_index,
    output wire [31:0] trace_word,
    output wire [1:0] trace_seen,
    output wire [7:0] profile_activity,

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
    logic picture_valid, picture_ready, sample_valid, sample_ready;
    logic [15:0] picture_width, picture_height;
    logic [1:0] sample_plane;
    logic [12:0] sample_x, sample_y;
    logic [79:0] sample_data;
    logic [7:0] sample_keep;
    logic owned, frame_status_valid, frame_status_ready, result_ready;
    logic decoder_error, video_error;
    wire [4:0] decoder_activity;
    // Each bit can be counted independently on a rising edge. The low three
    // bits cover the first three entropy workers. Pipeline stages can overlap.
    assign profile_activity = PROFILE_ACTIVITY ? {
        byte_valid && !byte_ready,
        sample_valid && !sample_ready,
        decoder_activity[4:3],
        owned && in_ready && !in_valid,
        decoder_activity[2:0]
    } : '0;
    assign decoder_diagnostics = {picture_width[11:0], picture_height[11:0],
                                  owned, frame_status_valid, decoder_error, video_error};

    wire pipeline_reset = reset || soft_reset;
    assign frame_status_ready = owned ? result_ready : 1'b1;
    assign picture_committed = !pipeline_reset && owned && frame_status_valid &&
                               result_ready && decoder_status_code == 0;
    assign error = decoder_error || video_error;

    always_ff @(posedge clk) begin
        if (pipeline_reset) begin
            owned <= 0;
            decoder_error <= 0;
        end else begin
            if (picture_valid && picture_ready) owned <= 1;
            if (frame_status_valid && frame_status_ready) begin
                owned <= 0;
                if (decoder_status_code != 0 || !owned) decoder_error <= 1;
            end
        end
    end

    wire [2:0][31:0] coefficient_trace;
    wire [1:0] addressed_plane_trace;

    prores_packet_decode_split #(
        .LANES(DECODER_LANES), .INTERLEAVED_IDCT(1'b1), .READ_CLEAR(READ_CLEAR),
        .STREAM_CAPTURE(1'b1), .DIRECT_STREAM(DIRECT_STREAM), .PARALLEL_PASSES(PARALLEL_PASSES),
        .BUFFER_PAYLOAD(AVC_STRIPS), .TRACE_BLOCK(TRACE_BLOCK), .TRACE_SLICE(TRACE_SLICE), .TRACE_STAGES(TRACE_STAGES), .PROFILE_ACTIVITY(PROFILE_ACTIVITY)
    ) decoder (
        .clk, .reset(pipeline_reset), .in_valid, .in_last, .in_data, .in_ready,
        .frame_valid(picture_valid), .frame_ready(picture_ready),
        .width(picture_width), .height(picture_height), .slice_count(),
        .color_primaries(), .transfer_characteristics(), .matrix_coefficients(),
        .out_valid(sample_valid), .out_ready(sample_ready), .out_plane(sample_plane),
        .out_x(sample_x), .out_y(sample_y), .out_slice(),
        .out_pixel(sample_data), .out_keep(sample_keep), .status_valid(frame_status_valid),
        .status_ready(frame_status_ready), .status(decoder_status_code),
        .trace_index, .trace_word, .trace_seen, .profile_activity(decoder_activity), .slice_fault, .coefficient_trace
    );

    if (TRACE_STAGES) begin : sample_fingerprints
        logic [2:0][31:0] reconstructed, scaled;
        logic reconstructed_pending, scaled_pending;
        logic [1:0] reconstructed_plane, scaled_plane;
        logic [31:0] reconstructed_word, scaled_word;
        wire [79:0] pixels = sample_data;
        wire [31:0] folded = pixels[31:0] ^ {pixels[60:32], pixels[63:61]} ^
                             {9'd0, pixels[79:64], 7'd0};
        wire [31:0] prior_reconstructed = reconstructed[reconstructed_plane];
        wire [31:0] prior_scaled = scaled[scaled_plane];
        assign stage_trace = {scaled, reconstructed, coefficient_trace};
        always_ff @(posedge clk) begin
            if (pipeline_reset || (picture_valid && picture_ready)) begin
                reconstructed <= '0;
                scaled <= '0;
                reconstructed_pending <= 0;
                scaled_pending <= 0;
            end else begin
                reconstructed_pending <= sample_valid && sample_ready;
                scaled_pending <= decoded_accept;
                if (sample_valid && sample_ready) begin
                    reconstructed_plane <= sample_plane;
                    reconstructed_word <= folded;
                end
                if (decoded_accept) begin
                    scaled_plane <= addressed_plane_trace;
                    scaled_word <= decoded_data;
                end
                if (reconstructed_pending)
                    reconstructed[reconstructed_plane] <=
                        {prior_reconstructed[26:0], prior_reconstructed[31:27]} + reconstructed_word;
                if (scaled_pending)
                    scaled[scaled_plane] <= {prior_scaled[26:0], prior_scaled[31:27]} + scaled_word;
            end
        end
    end else begin : no_sample_fingerprints
        assign stage_trace = '0;
    end

    prores_scale_encode_axi #(
        .FRAME_BASE(FRAME_BASE), .READ_BURST_BEATS(READ_BURST_BEATS),
        .WRITE_GATHER_LINES(WRITE_GATHER_LINES), .EARLY_SCALE(EARLY_SCALE || AVC_PCM_OUTPUT), .DIRECT_SUM(DIRECT_SUM),
        .AVC_PCM_OUTPUT(AVC_PCM_OUTPUT), .AVC_STRIPS(AVC_STRIPS), .AVC_WIDE(AVC_WIDE)
    ) video (
        .result_valid(frame_status_valid && owned), .result_supported(decoder_status_code == 0),
        .error(video_error), .*
    );
endmodule
