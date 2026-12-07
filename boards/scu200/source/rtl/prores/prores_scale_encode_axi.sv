`timescale 1ns/1ps

// Join a progressive 3840x2160 10-bit ProRes 422 decoder to the
// existing pitched surface bank, 2x NV12 scaler and AV1 encoder.
module prores_scale_encode_axi #(
    parameter logic [63:0] FRAME_BASE = 64'h84000000,
    parameter int READ_BURST_BEATS = 16,
    parameter int WRITE_GATHER_LINES = 4,
    parameter bit EARLY_SCALE = 0,
    parameter bit DIRECT_SUM = 0,
    parameter bit AVC_PCM_OUTPUT = 0,
    parameter bit AVC_STRIPS = 0,
    parameter bit AVC_WIDE = 0
) (
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 clk CLK",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME clk, ASSOCIATED_BUSIF M_AXI, ASSOCIATED_RESET reset" *)
    input logic clk,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 reset RST",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME reset, POLARITY ACTIVE_HIGH" *)
    input logic reset,
    input logic soft_reset,
    output logic soft_reset_done,

    input logic picture_valid,
    output logic picture_ready,
    input logic [15:0] picture_width, picture_height,
    input logic sample_valid,
    output logic sample_ready,
    input logic [1:0] sample_plane,
    input logic [12:0] sample_x, sample_y,
    input logic [79:0] sample_data,
    input logic [7:0] sample_keep,
    input logic result_valid, result_supported,
    output logic result_ready,

    output logic byte_valid,
    input logic byte_ready,
    output logic [7:0] byte_data,
    output logic byte_last, keyframe, error,
    output logic decoded_accept,
    output logic [31:0] decoded_data,
    output logic scaled_accept,
    output logic [15:0] scaled_data,
    output wire [1:0] addressed_plane_trace,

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
        initial $fatal(1, "ProRes frame store base must be 4 KiB aligned");
    end

    wire pipeline_reset = reset || soft_reset;
    logic picture_active, surface_ready, sample_error;
    logic pending, high_half;
    logic [1:0] pending_plane;
    logic [12:0] pending_x, pending_y;
    logic [79:0] pending_data;
    logic [2:0] convert_ready, plane_valid, plane_ready;
    logic [2:0][12:0] plane_x, plane_y;
    logic [2:0][31:0] plane_data;
    logic [1:0] queued_words [3];
    logic info_valid, info_supported, decoded_valid, decoded_ready, encode_error;
    logic write_valid, write_ready, write_flush, write_idle, write_error;
    logic read_invalidate, read_valid, read_ready, read_rsp_valid, read_rsp_ready, read_error;
    logic [31:0] write_addr, write_data, read_addr, read_rsp_data;

    wire legal_sample = sample_plane < 3 && sample_y < 2160 && sample_x[2:0] == 0 &&
                        sample_x < (sample_plane == 0 ? 3840 : 1920) && sample_keep == '1;
    wire last_half = pending && high_half && convert_ready[pending_plane];
    wire take_sample = sample_valid && sample_ready;
    wire new_picture = picture_valid && picture_ready;
    wire successful_result = result_supported && !sample_error;
    wire planes_idle;
    wire accept_samples = !pipeline_reset && picture_active && !result_valid;
    wire discard = result_valid && result_ready && !successful_result;

    assign picture_ready = !pipeline_reset && !picture_active && surface_ready;

    if (!AVC_STRIPS) assign decoded_accept = decoded_valid && decoded_ready;

    always_ff @(posedge clk) begin
        if (pipeline_reset) begin
            picture_active <= 0;
            sample_error <= 0;
            error <= 0;
        end else begin
            if (new_picture) begin
                picture_active <= 1;
                sample_error <= picture_width != 3840 || picture_height != 2160;
            end
            if (result_valid && result_ready)
                picture_active <= 0;
            if (take_sample && !legal_sample) sample_error <= 1;
            if ((info_valid && !info_supported) || encode_error || (read_rsp_valid && read_error))
                error <= 1;
        end
    end

    if (EARLY_SCALE) begin : early_scale
        wire [2:0] idle;
        assign planes_idle = &idle;
        assign sample_ready = accept_samples && (!legal_sample || convert_ready[sample_plane]);

        for (genvar plane=0; plane<3; plane++) begin : convert
            prores_scale_plane #(.CHROMA(plane != 0), .WIDTH(plane == 0 ? 3840 : 1920)) stage (
                .clk, .reset(pipeline_reset || discard),
                .in_valid(take_sample && legal_sample && !sample_error && sample_plane == 2'(plane)),
                .in_ready(convert_ready[plane]), .in_x(sample_x), .in_y(sample_y),
                .in_data(sample_data), .idle(idle[plane]),
                .out_valid(plane_valid[plane]), .out_ready(plane_ready[plane]),
                .out_x(plane_x[plane]), .out_y(plane_y[plane]), .out_data(plane_data[plane])
            );
        end
    end else begin : full_scale
        assign planes_idle = !pending && queued_words[0] == 0 &&
                             queued_words[1] == 0 && queued_words[2] == 0;
        assign sample_ready = accept_samples && (!pending || last_half);
        always_ff @(posedge clk) begin
            if (pipeline_reset || discard) begin
                pending <= 0;
                high_half <= 0;
            end else begin
                if (pending && convert_ready[pending_plane]) begin
                    high_half <= !high_half;
                    if (high_half) pending <= 0;
                end
                if (take_sample && legal_sample && !sample_error) begin
                    pending <= 1;
                    high_half <= 0;
                    pending_plane <= sample_plane;
                    pending_x <= sample_x;
                    pending_y <= sample_y;
                    pending_data <= sample_data;
                end
            end
        end

        for (genvar plane=0; plane<3; plane++) begin : convert
            wire valid = pending && pending_plane == 2'(plane);
            wire take_word = valid && convert_ready[plane] && (plane == 0 || pending_y[0]);
            wire emit_word = plane_valid[plane] && plane_ready[plane];
            // The chroma RAM stage can own an odd-row word before it asserts
            // out_valid. Keep status separate from conversion until it drains.
            always_ff @(posedge clk) begin
                if (pipeline_reset || discard) queued_words[plane] <= 0;
                else case ({take_word,emit_word})
                    2'b10: queued_words[plane] <= queued_words[plane]+1'b1;
                    2'b01: queued_words[plane] <= queued_words[plane]-1'b1;
                    default: ;
                endcase
            end

            prores_plane_to_nv12 #(.CHROMA(plane != 0), .ROW_SAMPLES(1920)) stage (
                .clk, .reset(pipeline_reset || discard),
                .in_valid(valid), .in_ready(convert_ready[plane]),
                .in_x(pending_x + (high_half ? 13'd4 : 13'd0)), .in_y(pending_y),
                .in_data(high_half ? pending_data[79:40] : pending_data[39:0]),
                .out_valid(plane_valid[plane]), .out_ready(plane_ready[plane]),
                .out_x(plane_x[plane]), .out_y(plane_y[plane]), .out_data(plane_data[plane])
            );
        end
    end

    if (!DIRECT_SUM || AVC_STRIPS) assign addressed_plane_trace = 0;

    if (AVC_STRIPS) begin : avc_strips
        assign decoded_valid = 0;
        assign decoded_ready = 0;
        assign scaled_accept = 0;
        assign scaled_data = 0;
        assign info_valid = 0;
        assign info_supported = 1;
        assign read_rsp_valid = 0;
        assign read_error = 0;
        assign soft_reset_done = soft_reset && !reset;
        assign keyframe = 1;
        assign {arvalid, araddr, arlen, rready, awvalid, awaddr, awlen, wvalid, wdata, wstrb, wlast, bready} = '0;
        prores_avc_strips #(.WIDE(AVC_WIDE)) strips (
            .clk, .reset(pipeline_reset), .picture_valid(picture_valid && !picture_active),
            .picture_ready(surface_ready), .result_valid(result_valid && picture_active),
            .result_supported(successful_result), .planes_idle, .result_ready, .error(encode_error),
            .plane_valid, .plane_ready, .plane_x, .plane_y, .plane_data,
            .sample_word_accepted(decoded_accept), .sample_word(decoded_data),
            .byte_valid, .byte_last, .byte_data, .byte_ready
        );
    end else if (DIRECT_SUM) begin : direct_sum
        logic [19:0] counts [3];
        logic fault, finished;
        wire encoder_error;
        wire sum_ready;
        wire [1:0] plane = plane_valid[0] ? 2'd0 : plane_valid[1] ? 2'd1 : 2'd2;
        wire pending_pixel = |plane_valid;
        wire [12:0] x = plane_x[plane], y = plane_y[plane];
        wire [10:0] block = plane == 0 ? (11'(y >> 5) * 11'd60 + 11'(x >> 5)) :
                                         (11'(y >> 4) * 11'd60 + 11'(x >> 4));
        wire all_pixels = counts[0] == 20'd518400 && counts[1] == 20'd129600 && counts[2] == 20'd129600;
        wire end_frame = result_valid && picture_active && planes_idle;
        wire sum_commit = end_frame && successful_result && all_pixels && !finished;
        wire take = pending_pixel && sum_ready;

        assign plane_ready = {sum_ready && plane == 2, sum_ready && plane == 1, sum_ready && plane == 0};
        assign result_ready = end_frame && (!successful_result || !all_pixels || !sum_ready && finished);
        assign surface_ready = sum_ready;
        assign addressed_plane_trace = plane;
        assign decoded_valid = pending_pixel;
        assign decoded_ready = sum_ready;
        assign decoded_data = plane_data[plane];
        assign scaled_accept = 0;
        assign scaled_data = 0;
        assign info_valid = 0;
        assign info_supported = 1;
        assign read_rsp_valid = 0;
        assign read_error = 0;
        assign encode_error = fault || encoder_error;
        assign soft_reset_done = soft_reset && !reset;
        assign {arvalid, araddr, arlen, rready, awvalid, awaddr, awlen, wvalid, wdata, wstrb, wlast, bready} = '0;

        always_ff @(posedge clk) begin
            if (pipeline_reset || new_picture) begin
                counts[0] <= 0;
                counts[1] <= 0;
                counts[2] <= 0;
                fault <= 0;
                finished <= 0;
            end else begin
                if (take) counts[plane] <= counts[plane] + 1'b1;
                if (sum_commit) finished <= 1;
                if (end_frame && (!successful_result || !all_pixels)) fault <= 1;
            end
        end

        color_hd_spatial #(.ADDRESSED_INPUT(1)) encoder (
            .clk, .reset(pipeline_reset), .pixel_valid(1'b0), .pixel_ready(), .pixel_data(16'd0),
            .force_key(1'b0), .addressed_valid(pending_pixel), .addressed_end(end_frame && all_pixels && successful_result),
            .addressed_ready(sum_ready), .addressed_plane(plane), .addressed_block(block), .addressed_data(decoded_data),
            .byte_valid, .byte_ready, .byte_data, .byte_last, .keyframe,
            .error(encoder_error), .recon_address(11'd0), .recon_block()
        );
    end else begin : frame_buffer
        hevc_natural_surface_io #(
            .WIDTH(EARLY_SCALE ? 1920 : 3840), .HEIGHT(EARLY_SCALE ? 1080 : 2160),
            .Y_PITCH(EARLY_SCALE ? 2048 : 4096), .C_PITCH(EARLY_SCALE ? 1024 : 2048),
            .AVC_ORDER(AVC_PCM_OUTPUT)
        ) surfaces (
            .clk, .reset(pipeline_reset),
            .picture_valid(picture_valid && !picture_active), .picture_ready(surface_ready),
            .result_valid(result_valid && picture_active), .result_ready,
            .result_supported(successful_result), .planes_idle,
            .plane_valid, .plane_ready, .plane_x, .plane_y, .plane_data,
            .info_valid, .info_supported, .info_ready(1'b1),
            .pixel_valid(decoded_valid), .pixel_ready(decoded_ready), .pixel_data(decoded_data),
            .pixel_uv(), .pixel_last(),
            .write_valid, .write_flush, .write_ready, .write_idle, .memory_error(write_error),
            .write_addr, .write_data, .read_invalidate, .read_valid, .read_ready, .read_addr,
            .read_rsp_valid, .read_rsp_ready, .read_rsp_data
        );

        if (AVC_PCM_OUTPUT) begin : encode_avc
            logic [1:0] lane;
            wire sample_ready;
            assign decoded_ready = sample_ready && lane == 3;
            assign scaled_accept = 0;
            assign scaled_data = 0;
            assign keyframe = 1;
            assign encode_error = 0;
            always_ff @(posedge clk) begin
                if (pipeline_reset) lane <= 0;
                else if (decoded_valid && sample_ready) lane <= lane + 1'b1;
            end
            avc_pcm_encode encoder (
                .clk, .reset(pipeline_reset), .in_valid(decoded_valid),
                .in_data(decoded_data[8*lane+:8]), .in_ready(sample_ready),
                .out_ready(byte_ready), .out_valid(byte_valid), .out_last(byte_last), .out_data(byte_data)
            );
        end else if (EARLY_SCALE) begin : encode_hd
            logic high_word;
            wire pixel_ready;
            assign decoded_ready = pixel_ready && high_word;
            assign scaled_accept = decoded_valid && pixel_ready;
            assign scaled_data = high_word ? decoded_data[31:16] : decoded_data[15:0];
            always_ff @(posedge clk) begin
                if (pipeline_reset) high_word <= 0;
                else if (scaled_accept) high_word <= !high_word;
            end
            color_hd_spatial #(.INTER_RESIDUALS(1), .EXACT_RATE(1)) encoder (
                .clk, .reset(pipeline_reset), .pixel_valid(decoded_valid), .pixel_ready, .pixel_data(scaled_data),
                .force_key(1'b0), .addressed_valid(1'b0), .addressed_end(1'b0), .addressed_ready(),
                .addressed_plane(2'd0), .addressed_block(11'd0), .addressed_data(32'd0), .byte_valid, .byte_ready, .byte_data, .byte_last, .keyframe,
                .error(encode_error), .recon_address(11'd0), .recon_block()
            );
        end else begin : scale_then_encode
            scale_encode_hd video (
                .clk, .reset(pipeline_reset), .s_valid(decoded_valid), .s_ready(decoded_ready), .s_data(decoded_data),
                .byte_valid, .byte_ready, .byte_data, .byte_last, .keyframe, .error(encode_error),
                .scaled_accept, .scaled_data
            );
        end

        pitched_word_ddr #(
            .READ_BURST_BEATS(READ_BURST_BEATS), .WRITE_GATHER_LINES(WRITE_GATHER_LINES)
        ) frame_store (
            .clk, .reset, .soft_reset, .soft_reset_done,
            .write_valid, .write_flush, .write_ready, .write_idle, .write_error,
            .write_address(FRAME_BASE + 64'(write_addr)), .write_word(write_data),
            .read_valid, .read_invalidate, .read_ready, .read_address(FRAME_BASE + 64'(read_addr)),
            .response_valid(read_rsp_valid), .response_ready(read_rsp_ready), .response_word(read_rsp_data),
            .response_error(read_error),
            .arvalid, .arready, .araddr, .arlen, .rvalid, .rready, .rdata, .rresp, .rlast,
            .awvalid, .awready, .awaddr, .awlen, .wvalid, .wready, .wdata, .wstrb, .wlast,
            .bvalid, .bready, .bresp
        );
    end
endmodule
