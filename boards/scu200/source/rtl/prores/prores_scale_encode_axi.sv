`timescale 1ns/1ps

// Join a progressive 3840x2160 10-bit ProRes 422 decoder to the
// existing pitched surface bank, 2x NV12 scaler and AV1 encoder.
module prores_scale_encode_axi #(
    parameter logic [63:0] FRAME_BASE = 64'h84000000,
    parameter int READ_BURST_BEATS = 16,
    parameter int WRITE_GATHER_LINES = 4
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
    wire planes_idle = !pending && queued_words[0] == 0 &&
                       queued_words[1] == 0 && queued_words[2] == 0;

    assign picture_ready = !pipeline_reset && !picture_active && surface_ready;
    assign sample_ready = !pipeline_reset && picture_active && !result_valid &&
                          (!pending || last_half);
    assign decoded_accept = decoded_valid && decoded_ready;

    always_ff @(posedge clk) begin
        if (pipeline_reset) begin
            picture_active <= 0;
            sample_error <= 0;
            pending <= 0;
            high_half <= 0;
            error <= 0;
        end else begin
            if (new_picture) begin
                picture_active <= 1;
                sample_error <= picture_width != 3840 || picture_height != 2160;
            end
            if (result_valid && result_ready)
                picture_active <= 0;
            if (pending && convert_ready[pending_plane]) begin
                high_half <= !high_half;
                if (high_half) pending <= 0;
            end
            if (take_sample) begin
                if (!legal_sample) sample_error <= 1;
                if (legal_sample && !sample_error) begin
                    pending <= 1;
                    high_half <= 0;
                    pending_plane <= sample_plane;
                    pending_x <= sample_x;
                    pending_y <= sample_y;
                    pending_data <= sample_data;
                end
            end
            if ((result_valid && result_ready && !successful_result)) begin
                pending <= 0;
                high_half <= 0;
            end
            if ((info_valid && !info_supported) || encode_error || (read_rsp_valid && read_error))
                error <= 1;
        end
    end

    for (genvar plane=0; plane<3; plane++) begin : convert
        wire valid = pending && pending_plane == 2'(plane);
        wire take_word = valid && convert_ready[plane] && (plane == 0 || pending_y[0]);
        wire emit_word = plane_valid[plane] && plane_ready[plane];
        // The chroma RAM stage can own an odd-row word before it asserts
        // out_valid. Keep status separate from conversion until it drains.
        wire discard = result_valid && result_ready && !successful_result;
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

    hevc_natural_surface_io surfaces (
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

    scale_encode_hd video (
        .clk, .reset(pipeline_reset), .s_valid(decoded_valid), .s_ready(decoded_ready), .s_data(decoded_data),
        .byte_valid, .byte_ready, .byte_data, .byte_last, .keyframe, .error(encode_error),
        .scaled_accept, .scaled_data
    );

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
endmodule
