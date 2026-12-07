// SPDX-License-Identifier: 0BSD
module avant_prores_avc_fast #(
    parameter bit AVC_WIDE = 0,
    parameter int AVC_PROFILE_LANES = 0,
    parameter bit SUPERSPEED = 0,
    parameter bit PRORES_AV1 = 0,
    parameter bit PRORES_AV1_SUPERSPEED = 0,
    parameter bit PRORES_AV1_BUFFERED3 = 0,
    parameter bit PRORES_AV1_BUFFERED3_DIAG = 0,
    parameter bit PRORES_AV1_FAST_INGRESS = 0,
    parameter bit PRORES_AV1_BURST = 0,
    parameter bit PRORES_AV1_BURST_REGISTERED_READ = 0,
    parameter bit PRORES_AV1_BURST_BATCH = 0
) (
    input wire clk125, reset_n,
    input wire ft601_clk, ft601_rxf_n, ft601_txe_n,
    inout wire [31:0] ft601_data,
    inout wire [3:0] ft601_be,
    output wire ft601_oe_n, ft601_rd_n, ft601_wr_n, ft601_siwu_n, ft601_reset_n
);
    localparam bit REGISTER_BURST = PRORES_AV1_BURST_REGISTERED_READ || PRORES_AV1_BURST_BATCH;
    localparam bit BURST = PRORES_AV1_BURST || REGISTER_BURST;
    (* syn_keep = 1 *) wire sys_clk;
    wire pll_locked;
    wire reset_request = !reset_n || !pll_locked;
    (* syn_preserve = 1, async_reg = "true" *) reg [2:0] sys_reset = '1, usb_reset = '1;
    always @(posedge sys_clk or posedge reset_request)
        if (reset_request) sys_reset <= '1;
        else sys_reset <= {sys_reset[1:0], 1'b0};
    always @(posedge ft601_clk or posedge reset_request)
        if (reset_request) usb_reset <= '1;
        else usb_reset <= {usb_reset[1:0], 1'b0};
    wire rst = sys_reset[2];
    wire ft_reset = usb_reset[2];

    avant_pll sys_pll(.clki_i(clk125), .rstn_i(reset_n), .clkop_o(sys_clk), .clkos_o(), .lock_o(pll_locked));
    assign ft601_reset_n = reset_n;
    assign ft601_siwu_n = 1'b1;

    wire ft_rx_v, ft_rx_r, ft_tx_v, ft_tx_r, ft_tx_last;
    wire [31:0] ft_rx_data, ft_tx_data;
    wire [3:0] ft_rx_be;
    ft601_bridge phy (
        .clk(ft601_clk), .reset_n(!ft_reset), .rxf_n(ft601_rxf_n), .txe_n(ft601_txe_n),
        .data(ft601_data), .be(ft601_be), .oe_n(ft601_oe_n), .rd_n(ft601_rd_n), .wr_n(ft601_wr_n),
        .bus_released(), .rx_valid(ft_rx_v), .rx_ready(ft_rx_r), .rx_data(ft_rx_data), .rx_be(ft_rx_be),
        .tx_valid(ft_tx_v), .tx_ready(ft_tx_r), .tx_data(ft_tx_data), .tx_last(ft_tx_last),
        .rx_gray(), .tx_gray(), .diag_state(), .diag_count(), .diag_packets(), .level_gray()
    );

    wire rx_valid, rx_ready, tx_valid, tx_ready, tx_last;
    wire [31:0] rx_data, tx_data;
    wire [3:0] rx_be;
    if (PRORES_AV1_FAST_INGRESS || BURST) begin : fast_receive
        avant_usb_rx_fifo #(
            .WIDTH(36), .DEPTH(16), .REGISTER_OUTPUT(REGISTER_BURST)
        ) usb_receive_fifo (
            .wclk(ft601_clk), .wrst(ft_reset), .wvalid(ft_rx_v), .wready(ft_rx_r), .wdata({ft_rx_be, ft_rx_data}),
            .rclk(sys_clk), .rrst(rst), .rvalid(rx_valid), .rready(rx_ready), .rdata({rx_be, rx_data})
        );
    end else begin : mailbox_receive
        avant_usb_mailbox #(.WIDTH(36)) usb_receive (
            .wclk(ft601_clk), .wrst(ft_reset), .wvalid(ft_rx_v), .wready(ft_rx_r), .wdata({ft_rx_be, ft_rx_data}),
            .rclk(sys_clk), .rrst(rst), .rvalid(rx_valid), .rready(rx_ready), .rdata({rx_be, rx_data})
        );
    end
    if (BURST) begin : fast_transmit
        avant_usb_rx_fifo #(
            .WIDTH(33), .DEPTH(16), .REGISTER_OUTPUT(REGISTER_BURST)
        ) usb_transmit_fifo (
            .wclk(sys_clk), .wrst(rst), .wvalid(tx_valid), .wready(tx_ready), .wdata({tx_last, tx_data}),
            .rclk(ft601_clk), .rrst(ft_reset), .rvalid(ft_tx_v), .rready(ft_tx_r), .rdata({ft_tx_last, ft_tx_data})
        );
    end else begin : mailbox_transmit
        avant_usb_mailbox #(.WIDTH(33)) usb_transmit (
            .wclk(sys_clk), .wrst(rst), .wvalid(tx_valid), .wready(tx_ready), .wdata({tx_last, tx_data}),
            .rclk(ft601_clk), .rrst(ft_reset), .rvalid(ft_tx_v), .rready(ft_tx_r), .rdata({ft_tx_last, ft_tx_data})
        );
    end

    avant_prores_stream #(
        .AVC_WIDE(AVC_WIDE), .AVC_PROFILE_LANES(AVC_PROFILE_LANES),
        .SUPERSPEED(SUPERSPEED), .PRORES_AV1(PRORES_AV1), .PRORES_AV1_SUPERSPEED(PRORES_AV1_SUPERSPEED),
        .PRORES_AV1_BUFFERED3(PRORES_AV1_BUFFERED3), .PRORES_AV1_BUFFERED3_DIAG(PRORES_AV1_BUFFERED3_DIAG),
        .PRORES_AV1_FAST_INGRESS(PRORES_AV1_FAST_INGRESS), .PRORES_AV1_BURST(BURST),
        .PRORES_AV1_BURST_BATCH(PRORES_AV1_BURST_BATCH)
    ) stream (
        .clk(sys_clk), .rst, .rx_valid, .rx_ready, .rx_data, .rx_be,
        .tx_valid, .tx_ready, .tx_data, .tx_last
    );
endmodule

module avant_prores_stream #(
    parameter bit AVC_WIDE = 0,
    parameter int AVC_PROFILE_LANES = 0,
    parameter bit SUPERSPEED = 0,
    parameter bit PRORES_AV1 = 0,
    parameter bit PRORES_AV1_SUPERSPEED = 0,
    parameter bit PRORES_AV1_BUFFERED3 = 0,
    parameter bit PRORES_AV1_BUFFERED3_DIAG = 0,
    parameter bit PRORES_AV1_FAST_INGRESS = 0,
    parameter bit PRORES_AV1_BURST = 0,
    parameter bit PRORES_AV1_BURST_BATCH = 0
) (
    input wire clk, rst,
    input wire rx_valid,
    output wire rx_ready,
    input wire [31:0] rx_data,
    input wire [3:0] rx_be,
    output wire tx_valid,
    input wire tx_ready,
    output wire [31:0] tx_data,
    output wire tx_last
);
    wire flush, flush_done, error, s_valid, s_last, s_ready;
    wire raw_valid, raw_last, raw_ready, packed_valid, packed_last, packed_ready;
    wire [7:0] s_data, raw_data, packed_data;
    wire [5:0] trace_index;
    wire [31:0] trace_word;
    wire [1:0] trace_seen;
    localparam bit AV1_DIAG = PRORES_AV1_BUFFERED3_DIAG;
    localparam bit BURST = PRORES_AV1_BURST || PRORES_AV1_BURST_BATCH;
    localparam bit FAST_TRANSPORT = PRORES_AV1_FAST_INGRESS || BURST;
    localparam bit BUFFERED_AV1 = PRORES_AV1_BUFFERED3 || AV1_DIAG || FAST_TRANSPORT;
    localparam bit AV1 = PRORES_AV1 || PRORES_AV1_SUPERSPEED || BUFFERED_AV1;
    localparam bit PROFILE_AVC = !AV1 && AVC_PROFILE_LANES != 0;
    localparam bit PROFILE = PROFILE_AVC || FAST_TRANSPORT;
    localparam bit WIDE = !AV1 && (AVC_WIDE || PROFILE_AVC || SUPERSPEED);
    localparam int DECODER_LANES = PROFILE_AVC ? AVC_PROFILE_LANES : BUFFERED_AV1 ? 3 : 2;
    wire [4:0] profile_index;
    wire [31:0] profile_word;
    wire [7:0] profile_activity;
    wire profile_fault_latched;
    wire picture_committed;
    wire [3:0] decoder_status_code;
    wire [27:0] decoder_diagnostics;
    wire [415:0] slice_fault;
    wire [8:0][31:0] stage_trace;
    avant_stream_mailbox #(
        .ROUTE(AV1 ? 32'h31315641 : 32'h31525641), // AV11 / AVR1
        .INPUT_BYTES(BURST ? 262140 : 32768),
        .TRACE_BLOCK(WIDE), .PROFILE(PROFILE || AV1_DIAG), .PROFILE_WORDS(AV1_DIAG ? 30 : 10),
        .USB_PACKET_WORDS(SUPERSPEED || PRORES_AV1_SUPERSPEED || BUFFERED_AV1 ? 256 : 128),
        .OUTPUT_IDLE_CYCLES(BURST ? 131072 : 4096),
        .MAX_PICTURE_BYTES(AV1 ? 5*1024*1024 : 0), .SHORT_REPLY(FAST_TRANSPORT),
        .EARLY_INPUT(FAST_TRANSPORT), .WORD_COUNT_INPUT(BURST), .PREFETCH_INPUT(BURST),
        .BATCH_INPUT(PRORES_AV1_BURST_BATCH)
    ) stream_mailbox (
        .clk, .rst, .rx_valid, .rx_ready, .rx_data, .rx_be,
        .tx_valid, .tx_ready, .tx_data, .tx_last, .codec_online(1'b1),
        .codec_reset(flush), .codec_reset_done(flush_done), .codec_error(error),
        .s_valid, .s_last, .s_data, .s_ready,
        .m_valid(packed_valid), .m_last(packed_last), .m_data(packed_data), .m_ready(packed_ready),
        .trace_index, .trace_word, .trace_seen, .profile_index, .profile_word, .profile_fault_latched
    );

    prores_transcode_axi #(
        .FRAME_BASE(0), .DIRECT_STREAM(!BUFFERED_AV1), .READ_CLEAR(0), .PARALLEL_PASSES(1),
        .EARLY_SCALE(AV1), .DIRECT_SUM(AV1),
        .AVC_PCM_OUTPUT(!AV1), .AVC_STRIPS(!AV1), .AVC_WIDE(WIDE), .TRACE_BLOCK(WIDE),
        .DECODER_LANES(DECODER_LANES), .PROFILE_ACTIVITY(PROFILE), .TRACE_SLICE(AV1_DIAG), .TRACE_STAGES(AV1_DIAG)
    ) codec (
        .clk, .reset(rst), .soft_reset(flush), .soft_reset_done(flush_done),
        .in_valid(s_valid), .in_last(s_last), .in_data(s_data), .in_ready(s_ready),
        .picture_committed, .decoder_status_code, .decoder_diagnostics, .slice_fault, .stage_trace, .trace_index, .trace_word, .trace_seen,
        .profile_activity, .error,
        .byte_valid(raw_valid), .byte_ready(raw_ready), .byte_data(raw_data), .byte_last(raw_last), .keyframe(),
        .decoded_accept(), .decoded_data(), .scaled_accept(), .scaled_data(),
        .arvalid(), .arready(1'b0), .araddr(), .arlen(), .arsize(), .arburst(),
        .rvalid(1'b0), .rlast(1'b0), .rready(), .rresp(2'd0), .rdata(256'd0),
        .awvalid(), .awready(1'b0), .awaddr(), .awlen(), .awsize(), .awburst(),
        .wvalid(), .wready(1'b0), .wdata(), .wstrb(), .wlast(),
        .bvalid(1'b0), .bready(), .bresp(2'd0)
    );

    if (WIDE || AV1) begin : packed_output
        assign {packed_valid, packed_last, packed_data} = {raw_valid, raw_last, raw_data};
        assign raw_ready = packed_ready;
    end else begin : pack_output
        stream_run_pack pack (
            .clk, .reset(rst || flush), .in_valid(raw_valid), .in_last(raw_last),
            .in_data(raw_data), .in_ready(raw_ready), .out_ready(packed_ready),
            .out_valid(packed_valid), .out_last(packed_last), .out_data(packed_data)
        );
    end

    if (AV1_DIAG) begin : av1_diagnostics
        avant_prores_av1_diag diagnostic_regs (
            .clk, .reset(rst || flush), .accept(s_valid && s_ready), .in_data(s_data), .in_last(s_last),
            .output_last(packed_valid && packed_ready && packed_last), .picture_committed,
            .decoder_status_code, .decoder_diagnostics, .slice_fault, .stage_trace, .profile_index, .profile_word,
            .fault_locked(profile_fault_latched)
        );
    end else if (PROFILE) begin : profile_counters
        assign profile_fault_latched = 1'b0;
        logic counting;
        logic [31:0] clocks;
        logic [31:0] counts [0:7];
        wire first = !counting && s_valid && s_ready;
        wire last = packed_valid && packed_ready && packed_last;
        always_ff @(posedge clk) begin
            if (rst || flush || first) begin
                counting <= first;
                clocks <= {31'd0, first};
                for (int i = 0; i < 8; ++i) counts[i] <= {31'd0, first && profile_activity[i]};
            end else if (counting) begin
                counting <= !last && !error;
                clocks <= clocks + 1'b1;
                for (int i = 0; i < 8; ++i)
                    if (profile_activity[i]) counts[i] <= counts[i] + 1'b1;
            end
        end
        assign profile_word = profile_index == 0 ? 32'h31465250 :
                              profile_index == 1 ? clocks : counts[3'(profile_index - 2)];
    end else begin : no_profile
        assign profile_word = 0;
        assign profile_fault_latched = 1'b0;
    end
endmodule
