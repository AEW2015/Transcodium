// SPDX-License-Identifier: 0BSD
module avant_natural_codec #(
    parameter bit PRORES_CODEC = 0, PRORES_EARLY_SCALE = 0, PRORES_DIRECT_SUM = 0, PRORES_PARALLEL_PASSES = 0
) (
    input logic clk, rst, flush,
    input logic s_valid, s_last,
    input logic [7:0] s_data,
    output wire s_ready,
    output wire byte_valid,
    input logic byte_ready,
    output wire [7:0] byte_data,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] status,
    output wire [159:0] perf,
    output wire decoded_accept,
    output wire [31:0] decoded_data,
    output wire arvalid,
    input logic arready,
    output wire [32:0] araddr,
    output wire [7:0] arlen,
    output wire [2:0] arsize,
    output wire [1:0] arburst,
    input logic rvalid, rlast,
    output wire rready,
    input logic [1:0] rresp,
    input logic [255:0] rdata,
    output wire awvalid,
    input logic awready,
    output wire [32:0] awaddr,
    output wire [7:0] awlen,
    output wire [2:0] awsize,
    output wire [1:0] awburst,
    output wire wvalid,
    input logic wready,
    output wire [255:0] wdata,
    output wire [31:0] wstrb,
    output wire wlast,
    input logic bvalid,
    output wire bready,
    input logic [1:0] bresp
);
    logic resetting, active;
    logic [31:0] input_bytes, write_responses, read_beats;
    logic [73:0] decode_snapshot;
    wire [73:0] decode_perf;
    wire soft_reset_done, in_ready, byte_last, error;
    wire accept_input = !resetting && !flush && !done_valid;
    wire [63:0] full_araddr, full_awaddr;
    assign s_ready = in_ready && accept_input;
    assign araddr = full_araddr[32:0];
    assign awaddr = full_awaddr[32:0];
    assign perf = {read_beats, write_responses, decode_snapshot[63:0],
                   4'b0, decode_snapshot[73:64], input_bytes[17:0]};

    // The command pulse starts a coordinated drain. Hold reset until the AXI
    // adapter has retired transfers, then let it release before accepting bytes.
    always_ff @(posedge clk) begin
        if (rst) resetting <= 0;
        else if (flush) resetting <= 1;
        else if (soft_reset_done) resetting <= 0;

        if (rst || flush) begin
            active <= 0;
            done_valid <= 0;
            status <= 0;
        end else begin
            if (s_valid && s_ready) active <= 1;
            if (active && (error || (byte_valid && byte_ready && byte_last))) begin
                active <= 0;
                done_valid <= 1;
                status <= error ? 8'he7 : 8'h00;
            end
            if (done_valid && done_ready) done_valid <= 0;
        end
    end

    // Hold the measured request through response transmission and a timeout's
    // soft reset. Clear when accepting the next access unit's first byte.
    always_ff @(posedge clk) begin
        if (rst || (!active && s_valid && s_ready)) begin
            input_bytes <= rst ? 0 : 1;
            write_responses <= 0;
            read_beats <= 0;
            decode_snapshot <= 0;
        end else if (active && !flush) begin
            if (s_valid && s_ready) input_bytes <= input_bytes + 1'b1;
            if (bvalid && bready) write_responses <= write_responses + 1'b1;
            if (rvalid && rready) read_beats <= read_beats + 1'b1;
            decode_snapshot <= decode_perf;
        end
    end

    if (PRORES_CODEC) begin : prores_path
        wire [3:0] decoder_status_code;
        wire [27:0] decoder_diagnostics;
        logic [3:0] decoder_failure;
        logic [27:0] last_diagnostics;
        logic [9:0] input_crc, pixels_crc;
        logic [21:0] decoded_words;
        function automatic logic [9:0] crc_byte(input logic [9:0] previous, input logic [7:0] data);
            logic [9:0] crc;
            crc = previous ^ {data, 2'b0};
            for (int bit_index = 0; bit_index < 8; bit_index++)
                crc = {crc[8:0], 1'b0} ^ (crc[9] ? 10'h233 : 10'd0);
            return crc;
        endfunction
        wire first_byte = !active && s_valid && s_ready;
        always_ff @(posedge clk) begin
            if (rst || first_byte) begin
                decoded_words <= 0;
                pixels_crc <= 0;
                decoder_failure <= 0;
                last_diagnostics <= 0;
                input_crc <= rst ? 0 : crc_byte(0, s_data);
            end else if (active && !flush) begin
                if (decoded_accept) begin
                    decoded_words <= decoded_words + 1'b1;
                    pixels_crc <= crc_byte(crc_byte(crc_byte(crc_byte(pixels_crc,
                        decoded_data[7:0]), decoded_data[15:8]), decoded_data[23:16]), decoded_data[31:24]);
                end
                if (decoder_status_code != 0) decoder_failure <= decoder_status_code;
                last_diagnostics <= {decoder_diagnostics[27:4], last_diagnostics[3:0] | decoder_diagnostics[3:0]};
                if (s_valid && s_ready) input_crc <= crc_byte(input_crc, s_data);
            end
        end
        assign decode_perf = {input_crc, pixels_crc, decoded_words, last_diagnostics, decoder_failure};
        prores_transcode_axi #(
            .FRAME_BASE(0), .DIRECT_STREAM(1'b1), .READ_CLEAR(1'b0), .EARLY_SCALE(PRORES_EARLY_SCALE), .DIRECT_SUM(PRORES_DIRECT_SUM), .PARALLEL_PASSES(PRORES_PARALLEL_PASSES)
        ) codec (
            .clk, .reset(rst), .soft_reset(resetting), .soft_reset_done,
            .in_valid(s_valid && accept_input), .in_ready, .in_data(s_data), .in_last(s_last),
            .picture_committed(), .decoder_status_code, .decoder_diagnostics,
            .byte_valid, .byte_ready, .byte_data, .byte_last, .keyframe(), .error,
            .decoded_accept, .decoded_data, .scaled_accept(), .scaled_data(),
            .arvalid, .arready, .araddr(full_araddr), .arlen, .arsize, .arburst, .rvalid,
            .rlast, .rready, .rresp, .rdata, .awvalid, .awready, .awaddr(full_awaddr), .awlen, .awsize, .awburst,
            .wvalid, .wready, .wdata, .wstrb, .wlast, .bvalid, .bready, .bresp
        );
    end else begin : hevc_path
    hevc_natural_scale_encode_axi #(.PROFILE(1), .PRELOAD_CONTEXTS(0)) codec (
        .clk, .reset(rst), .soft_reset(resetting), .soft_reset_done,
        .in_valid(s_valid && accept_input), .in_ready, .in_data(s_data), .in_last(s_last),
        .byte_valid, .byte_ready, .byte_data, .byte_last, .keyframe(), .error,
        .decoded_accept, .decoded_data, .scaled_accept(), .scaled_data(), .perf(decode_perf),
        .arvalid, .arready, .araddr(full_araddr), .arlen, .arsize, .arburst, .rvalid,
        .rlast, .rready, .rresp, .rdata, .awvalid, .awready, .awaddr(full_awaddr),
        .awlen, .awsize, .awburst, .wvalid, .wready, .wdata, .wstrb, .wlast,
        .bvalid, .bready, .bresp
    );
    end
endmodule
