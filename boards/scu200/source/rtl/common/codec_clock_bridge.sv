`timescale 1ns/1ps

// The application and codec domains share a reset request/acknowledgment.
// Keep both clocks running during reset and FPGA operation.
module codec_clock_bridge #(
    parameter bit WAIT_MEMORY_DRAIN = 0,
    parameter int INPUT_WIDTH = 8,
    parameter bit RETURN_RESULT_FENCE = 0,
    parameter int RESULT_WIDTH = 8
) (
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 pcie_clk CLK",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME pcie_clk, ASSOCIATED_RESET pcie_reset, FREQ_HZ 250000000" *)
    input logic pcie_clk,
    input logic pcie_reset, pcie_flush,
    output logic pcie_online, pcie_codec_error,
    input logic pcie_hevc_valid,
    output logic pcie_hevc_ready,
    input logic [INPUT_WIDTH-1:0] pcie_hevc_data,
    input logic pcie_hevc_last,
    output logic pcie_av1_valid,
    input logic pcie_av1_ready,
    output logic [RESULT_WIDTH-1:0] pcie_av1_data,
    output logic pcie_av1_last, pcie_av1_keyframe,

    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 codec_clk CLK",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME codec_clk, ASSOCIATED_RESET codec_clock_reset:codec_reset, FREQ_HZ 200000000" *)
    input logic codec_clk,
    input logic codec_clock_reset,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 codec_reset RST",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME codec_reset, POLARITY ACTIVE_HIGH" *)
    output logic codec_reset,
    input logic codec_error, codec_memory_drained,
    output logic codec_hevc_valid,
    input logic codec_hevc_ready,
    output logic [INPUT_WIDTH-1:0] codec_hevc_data,
    output logic codec_hevc_last,
    input logic codec_av1_valid,
    output logic codec_av1_ready,
    input logic [RESULT_WIDTH-1:0] codec_av1_data,
    input logic codec_av1_last, codec_av1_keyframe,

    input logic pcie_fence_valid, pcie_fence_good,
    output logic pcie_fence_ready,
    output logic codec_fence_valid, codec_fence_good,
    input logic codec_fence_ready
);
    typedef enum logic [1:0] {ASSERT_FLUSH, RELEASE_FLUSH, ONLINE} state_t;
    state_t state;
    wire flush_request = state == ASSERT_FLUSH;
    (* ASYNC_REG = "TRUE" *) logic [1:0] codec_flush_sync;
    (* ASYNC_REG = "TRUE" *) logic [1:0] pcie_ack_sync, pcie_up_sync, pcie_error_sync;
    logic [3:0] codec_flush_hold;
    logic codec_online_q, codec_error_q;
    logic hevc_wr_busy, hevc_rd_busy, av1_wr_busy, av1_rd_busy;
    logic fence_wr_busy, fence_rd_busy;
    logic hevc_full, hevc_empty, av1_full, av1_empty;
    logic ingress_valid, ingress_skid_valid;
    logic [INPUT_WIDTH:0] ingress_word, ingress_skid_word;
    wire ingress_accept = pcie_hevc_valid && pcie_hevc_ready;
    wire ingress_write = pcie_online && ingress_valid && !hevc_wr_busy && !hevc_full;

    // Keep XPM reset synchronous to each FIFO's write clock. Codec flush
    // acknowledgment is delayed four codec clocks after request synchronization.
    wire pcie_fifo_reset = pcie_reset || flush_request;
    wire codec_fifo_reset = codec_clock_reset || codec_flush_sync[1];
    assign codec_reset = codec_fifo_reset || hevc_rd_busy || av1_wr_busy || fence_rd_busy;
    assign pcie_online = !pcie_reset && !pcie_flush && state == ONLINE && pcie_up_sync[1];
    assign pcie_codec_error = pcie_online && pcie_error_sync[1];
    assign pcie_hevc_ready = pcie_online && !ingress_skid_valid;
    assign pcie_av1_valid = pcie_online && !av1_rd_busy && !av1_empty;
    assign codec_hevc_valid = !codec_reset && !hevc_empty;
    assign codec_av1_ready = !codec_reset && !av1_full;

    always_ff @(posedge codec_clk) begin
        if (codec_clock_reset) begin
            codec_flush_sync <= '1;
            codec_flush_hold <= 0;
            codec_online_q <= 0;
            codec_error_q <= 0;
        end else begin
            codec_flush_sync <= {codec_flush_sync[0], flush_request};
            codec_flush_hold <= {codec_flush_hold[2:0],codec_flush_sync[1] &&
                                (!WAIT_MEMORY_DRAIN || codec_memory_drained)};
            codec_online_q <= !codec_reset;
            codec_error_q <= !codec_reset && codec_error;
        end
    end

    always_ff @(posedge pcie_clk) begin
        if (pcie_reset) begin
            pcie_ack_sync <= 0;
            pcie_up_sync <= 0;
            pcie_error_sync <= 0;
            state <= ASSERT_FLUSH;
        end else begin
            pcie_ack_sync <= {pcie_ack_sync[0],codec_flush_hold[3]};
            pcie_up_sync <= {pcie_up_sync[0],codec_online_q};
            pcie_error_sync <= {pcie_error_sync[0],codec_error_q};
            case (state)
                ASSERT_FLUSH: if (pcie_ack_sync[1]) state <= RELEASE_FLUSH;
                RELEASE_FLUSH: if (!pcie_ack_sync[1] && pcie_up_sync[1] &&
                                   !hevc_wr_busy && !av1_rd_busy && !fence_wr_busy) state <= ONLINE;
                ONLINE: if (pcie_flush) state <= ASSERT_FLUSH;
                default: state <= ASSERT_FLUSH;
            endcase
        end
    end

    // Stage packet beats in the PCIe clock domain. The spare entry absorbs
    // one beat when the async FIFO stalls, so the packet reader's ready path
    // no longer runs through the FIFO's RAM write control.
    always_ff @(posedge pcie_clk) begin
        if (!pcie_online) begin
            ingress_valid <= 0;
            ingress_skid_valid <= 0;
        end else if (ingress_write || !ingress_valid) begin
            ingress_valid <= ingress_skid_valid || ingress_accept;
            if (ingress_skid_valid) ingress_word <= ingress_skid_word;
            else if (ingress_accept) ingress_word <= {pcie_hevc_last,pcie_hevc_data};
            ingress_skid_valid <= 0;
        end else if (ingress_accept) begin
            ingress_skid_word <= {pcie_hevc_last,pcie_hevc_data};
            ingress_skid_valid <= 1;
        end
    end

    codec_stream_async #(.WIDTH(INPUT_WIDTH+1)) ingress (
        .wr_clk(pcie_clk), .wr_reset(pcie_fifo_reset),
        .wr_enable(ingress_write), .wr_data(ingress_word),
        .full(hevc_full), .wr_busy(hevc_wr_busy),
        .rd_clk(codec_clk), .rd_enable(codec_hevc_valid && codec_hevc_ready),
        .rd_data({codec_hevc_last,codec_hevc_data}), .empty(hevc_empty), .rd_busy(hevc_rd_busy)
    );
    codec_stream_async #(.WIDTH(RESULT_WIDTH+2)) egress (
        .wr_clk(codec_clk), .wr_reset(codec_fifo_reset),
        .wr_enable(codec_av1_valid && codec_av1_ready),
        .wr_data({codec_av1_keyframe,codec_av1_last,codec_av1_data}),
        .full(av1_full), .wr_busy(av1_wr_busy),
        .rd_clk(pcie_clk), .rd_enable(pcie_av1_valid && pcie_av1_ready),
        .rd_data({pcie_av1_keyframe,pcie_av1_last,pcie_av1_data}),
        .empty(av1_empty), .rd_busy(av1_rd_busy)
    );

    if (RETURN_RESULT_FENCE) begin : result_fences
        logic full, empty;
        assign pcie_fence_ready = pcie_online && !fence_wr_busy && !full;
        assign codec_fence_valid = !codec_reset && !empty;
        // Commit notifications follow egress order and share its flush epoch.
        codec_stream_async #(.WIDTH(1)) committed_result (
            .wr_clk(pcie_clk), .wr_reset(pcie_fifo_reset),
            .wr_enable(pcie_fence_valid && pcie_fence_ready), .wr_data(pcie_fence_good),
            .full, .wr_busy(fence_wr_busy),
            .rd_clk(codec_clk), .rd_enable(codec_fence_valid && codec_fence_ready),
            .rd_data(codec_fence_good), .empty, .rd_busy(fence_rd_busy)
        );
    end else begin : no_result_fences
        assign {fence_wr_busy, fence_rd_busy, codec_fence_valid, codec_fence_good} = '0;
        assign pcie_fence_ready = 1'b1;
    end
endmodule

module codec_stream_async #(
    parameter int WIDTH = 9
) (
    input logic wr_clk, wr_reset, wr_enable,
    input logic [WIDTH-1:0] wr_data,
    output logic full, wr_busy,
    input logic rd_clk, rd_enable,
    output logic [WIDTH-1:0] rd_data,
    output logic empty, rd_busy
);
    xpm_fifo_async #(
        .CDC_SYNC_STAGES(2), .FIFO_MEMORY_TYPE("distributed"),
        .FIFO_WRITE_DEPTH(64), .READ_DATA_WIDTH(WIDTH), .WRITE_DATA_WIDTH(WIDTH),
        .READ_MODE("fwft"), .FIFO_READ_LATENCY(0), .RELATED_CLOCKS(0),
        .USE_ADV_FEATURES("0000"), .SIM_ASSERT_CHK(1)
    ) fifo (
        .wr_clk, .rst(wr_reset), .wr_en(wr_enable), .din(wr_data),
        .full, .wr_rst_busy(wr_busy),
        .rd_clk, .rd_en(rd_enable), .dout(rd_data), .empty, .rd_rst_busy(rd_busy),
        .injectdbiterr(1'b0), .injectsbiterr(1'b0), .sleep(1'b0),
        .almost_empty(), .almost_full(), .data_valid(), .dbiterr(), .overflow(),
        .prog_empty(), .prog_full(), .rd_data_count(), .sbiterr(), .underflow(), .wr_ack(), .wr_data_count()
    );
endmodule
