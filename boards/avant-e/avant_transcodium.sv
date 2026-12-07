// SPDX-License-Identifier: 0BSD
module avant_transcodium #(
    parameter bit WITH_CODEC = 1, AVC_HEVC_STREAM = 0, AVC_HEVC_SUPERSPEED = 0
) (
    input wire reset_n, ft601_clk, ft601_rxf_n, ft601_txe_n,
    inout wire [31:0] ft601_data,
    inout wire [3:0] ft601_be,
    output wire ft601_oe_n, ft601_rd_n, ft601_wr_n, ft601_siwu_n, ft601_reset_n
);
    reg [2:0] reset_pipe = 0;
    always @(posedge ft601_clk or negedge reset_n)
        if (!reset_n) reset_pipe <= 0;
        else reset_pipe <= {reset_pipe[1:0], 1'b1};
    wire active = reset_pipe[2];
    assign ft601_reset_n = reset_n;
    assign ft601_siwu_n = 1'b1;

    wire rx_valid, rx_ready, tx_valid, tx_ready, tx_last;
    wire [31:0] rx_data, tx_data;
    wire [3:0] rx_be;
    ft601_bridge phy (
        .clk(ft601_clk), .reset_n(active), .rxf_n(ft601_rxf_n), .txe_n(ft601_txe_n),
        .data(ft601_data), .be(ft601_be), .oe_n(ft601_oe_n), .rd_n(ft601_rd_n), .wr_n(ft601_wr_n),
        .bus_released(), .rx_valid(rx_valid), .rx_ready(rx_ready), .rx_data(rx_data), .rx_be(rx_be),
        .tx_valid(tx_valid), .tx_ready(tx_ready), .tx_data(tx_data), .tx_last(tx_last),
        .rx_gray(), .tx_gray(), .diag_state(), .diag_count(), .diag_packets(), .level_gray()
    );

    if (AVC_HEVC_STREAM || AVC_HEVC_SUPERSPEED) begin : avc_stream
        wire codec_reset, codec_error, s_valid, s_last, s_ready, m_valid, m_last, m_ready;
        wire [7:0] s_data, m_data;
        avant_stream_mailbox #(.USB_PACKET_WORDS(AVC_HEVC_SUPERSPEED ? 256 : 128)) mailbox (
            .clk(ft601_clk), .rst(!active), .rx_valid, .rx_ready, .rx_data, .rx_be,
            .tx_valid, .tx_ready, .tx_data, .tx_last,
            .codec_online(1'b1), .codec_reset, .codec_reset_done(codec_reset),
            .codec_error, .s_valid, .s_last, .s_data, .s_ready, .m_valid, .m_last, .m_data, .m_ready,
            .profile_fault_latched(1'b0)
        );
        avc_hevc_pcm codec (
            .clk(ft601_clk), .reset(!active || codec_reset),
            .in_valid(s_valid), .in_last(s_last), .in_data(s_data), .in_ready(s_ready),
            .out_ready(m_ready), .out_valid(m_valid), .out_last(m_last), .out_data(m_data), .error(codec_error)
        );
    end else begin : fixed_reply
        avant_codec_protocol #(.WITH_CODEC(WITH_CODEC)) protocol (
            .clk(ft601_clk), .rst(!active), .rx_valid(rx_valid), .rx_ready(rx_ready),
            .rx_data(rx_data), .rx_be(rx_be), .tx_valid(tx_valid), .tx_ready(tx_ready),
            .tx_data(tx_data), .tx_last(tx_last), .memory_ready(1'b0), .memory_status(32'b0),
            .ext_flush(), .ext_input_valid(), .ext_input_last(), .ext_input_byte(), .ext_input_ready(1'b0),
            .ext_output_valid(1'b0), .ext_output_byte(8'b0), .ext_output_ready(),
            .ext_done_valid(1'b0), .ext_status(8'b0), .ext_perf(160'b0), .four_beats(), .ext_done_ready()
        );
    end
endmodule
