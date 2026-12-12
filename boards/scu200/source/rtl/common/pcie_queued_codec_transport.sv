`timescale 1ns/1ps

// Queued PCIe packet transport. All ports run on clk. AXI reset is the
// common packet-memory reset only; software, PF0 and link recovery use the
// separate drain boundary. Connect codec_link_ready and codec_reset to the PCIe
// side of codec_clock_bridge with memory drain enabled for a spatial core.
module pcie_queued_codec_transport #(
    parameter int CAPACITY_BEATS = 6144,
    parameter logic [63:0] INPUT_BASE = 64'h80000000,
    parameter logic [63:0] RESULT_BASE = 64'h80080000,
    parameter logic [63:0] SLOT_STRIDE = 64'h40000,
    parameter int INPUT_CAPACITY_BEATS = CAPACITY_BEATS,
    parameter logic [63:0] INPUT_SLOT_STRIDE = SLOT_STRIDE,
    parameter logic [31:0] INPUT_FOURCC = 32'd0,
    parameter int MAX_RX_REQUEST = 128,
    parameter int READ_WINDOW = 1,
    parameter int INPUT_WRITE_BURST_BEATS = 1,
    parameter int INPUT_READ_BURST_BEATS = 4,
    parameter bit AVC_SELFTEST = 0,
    parameter int INPUT_WIDTH = 8,
    parameter bit RX_FILL_SKID = 0,
    parameter bit RETURN_RESULT_FENCE = 0,
    parameter int RESULT_WRITE_BURST_BEATS = 1,
    parameter int RESULT_READ_BURST_BEATS = 1,
    parameter int RESULT_WIDTH = 8,
    parameter bit CAM5 = 0,
    parameter int CAM5_RAW_BYTES = 3133440
) (
    (* X_INTERFACE_INFO = "xilinx.com:signal:clock:1.0 clk CLK",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME clk, ASSOCIATED_BUSIF M_AXI, ASSOCIATED_RESET reset, FREQ_HZ 250000000" *)
    input logic clk,
    (* X_INTERFACE_INFO = "xilinx.com:signal:reset:1.0 reset RST",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME reset, POLARITY ACTIVE_HIGH" *)
    input logic reset,
    input logic bme, memory_ready,
    input logic recovery_request, requester_link_reset,
    output logic recovery_ack,
    input logic [255:0] cq_data,
    input logic [87:0] cq_user,
    input logic [7:0] cq_keep,
    input logic cq_valid, cq_last,
    output logic cq_ready,
    output logic [255:0] cc_data,
    output logic [32:0] cc_user,
    output logic [7:0] cc_keep,
    output logic cc_valid, cc_last,
    input logic cc_ready,
    output logic [255:0] rq_data,
    output logic [61:0] rq_user,
    output logic [7:0] rq_keep,
    output logic rq_valid, rq_last,
    input logic rq_ready,
    input logic [255:0] rc_data,
    input logic [42:0] rc_user,
    input logic rc_valid,

    output logic codec_reset,
    input logic codec_link_ready, codec_error, codec_needs_independent,
    output logic hevc_valid, hevc_last,
    input logic hevc_ready,
    output logic [INPUT_WIDTH-1:0] hevc_data,
    input logic av1_valid, av1_last, av1_keyframe,
    output logic av1_ready,
    input logic [RESULT_WIDTH-1:0] av1_data,
    output logic codec_fence_valid, codec_fence_good,
    input logic codec_fence_ready,

    // PCIe-clock descriptor and lease channels; CDC lives in the caller.
    input logic raw_desc_valid, raw_desc_slot, output logic raw_desc_ready,
    input logic [63:0] raw_desc_base, raw_desc_frame_id,
    output logic raw_release_valid, raw_release_slot, raw_release_good,
    output logic [63:0] raw_release_frame_id, input logic raw_release_ready,
    output logic raw_cmd_valid, input logic raw_cmd_ready,
    output logic [63:0] raw_cmd_base, raw_cmd_id, output logic raw_abort,
    input logic raw_data_valid, raw_data_last, input logic [255:0] raw_data,
    input logic [31:0] raw_data_keep, input logic [63:0] raw_data_id,
    output logic raw_data_ready, input logic raw_cancel_valid, output logic raw_cancel_ack,
    input logic raw_status_valid, raw_status_good, input logic [63:0] raw_status_id,
    output logic raw_status_ready,

    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARVALID" *)
    output logic arvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARREADY" *)
    input  logic arready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARADDR",
       X_INTERFACE_PARAMETER = "XIL_INTERFACENAME M_AXI, PROTOCOL AXI4, ADDR_WIDTH 64, DATA_WIDTH 256, NUM_READ_OUTSTANDING 1, NUM_WRITE_OUTSTANDING 1, MAX_BURST_LENGTH 16, SUPPORTS_NARROW_BURST 0, FREQ_HZ 250000000" *)
    output logic [63:0] araddr,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARLEN" *)
    output wire [7:0] arlen,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARSIZE" *)
    output wire [2:0] arsize,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI ARBURST" *)
    output wire [1:0] arburst,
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
    output wire [7:0] awlen,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI AWSIZE" *)
    output wire [2:0] awsize,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI AWBURST" *)
    output wire [1:0] awburst,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI WVALID" *)
    output logic wvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI WREADY" *)
    input  logic wready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI WDATA" *)
    output logic [255:0] wdata,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI WSTRB" *)
    output logic [31:0] wstrb,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI WLAST" *)
    output wire wlast,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI BVALID" *)
    input  logic bvalid,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI BREADY" *)
    output logic bready,
    (* X_INTERFACE_INFO = "xilinx.com:interface:aximm:1.0 M_AXI BRESP" *)
    input  logic [1:0] bresp
);
    localparam int PACKET_BYTES = CAPACITY_BEATS * 32;
    localparam int INPUT_PACKET_BYTES = INPUT_CAPACITY_BEATS * 32;
    if (!((INPUT_BASE+2*INPUT_SLOT_STRIDE <= RESULT_BASE) ||
          (RESULT_BASE+2*SLOT_STRIDE <= INPUT_BASE))) begin : overlaps
        initial $fatal(1, "compressed source and result DDR apertures overlap");
    end

    logic mmio_write, mmio_valid, mmio_ready, mmio_read_valid, mmio_read_ready;
    logic [11:0] mmio_address;
    logic [31:0] mmio_write_data, mmio_read_data;
    logic [3:0] mmio_write_keep;
    logic quiesce, reset_request, reset_ack, completer_idle, requester_idle;
    logic input_store_idle, result_store_idle, association_idle;
    logic was_quiesced, codec_flushing, codec_offline_seen;
    logic input_fault, result_fault, association_fault;
    logic force_latched, function_ack_latched;
    logic rq_offered, rq_tail_owned, rc_pending;
    logic [255:0] dma_rq_data;
    logic [61:0] dma_rq_user;
    logic [7:0] dma_rq_keep;
    logic dma_rq_valid, dma_rq_last;
    wire force_stop = recovery_request || requester_link_reset || force_latched;
    wire preserve_rq = !requester_link_reset && (rq_offered || rq_tail_owned);
    wire permit_rq = !reset && (!force_stop || preserve_rq);
    wire forced_dma_drained = !(rq_offered || rq_tail_owned || rc_pending);
    wire requester_abort = requester_link_reset || (force_stop && forced_dma_drained);
    wire packet_stores_idle = input_store_idle && result_store_idle;
    logic cam5_idle, cam5_fault;
    wire codec_drained = !codec_flushing && !codec_reset && codec_link_ready;
    wire adapters_idle = packet_stores_idle && association_idle && codec_drained && cam5_idle &&
                         (force_stop ? forced_dma_drained && (completer_idle || requester_link_reset) : requester_idle);
    assign codec_reset = !reset && quiesce && !was_quiesced;
    assign recovery_ack = force_stop && function_ack_latched;
    assign {rq_data,rq_user,rq_keep,rq_last} = {dma_rq_data,dma_rq_user,dma_rq_keep,dma_rq_last};
    assign rq_valid = dma_rq_valid && permit_rq;

    // FLR closes new RQ/CQ immediately while preserving any advertised
    // request, started posted tail, and accepted nonposted completion.
    // The hard-link reset input alone abandons invalidated PCIe ownership.
    // Software queue reset instead drains the existing mover command.
    always_ff @(posedge clk) begin
        if (reset) begin
            force_latched <= 0;
            function_ack_latched <= 0;
            was_quiesced <= 0;
            codec_flushing <= 0;
            codec_offline_seen <= 0;
        end else begin
            if (recovery_request || requester_link_reset) force_latched <= 1;
            else if (function_ack_latched) force_latched <= 0;
            function_ack_latched <= reset_ack && force_stop;
            was_quiesced <= quiesce;
            if (codec_reset) begin
                codec_flushing <= 1;
                codec_offline_seen <= !codec_link_ready;
            end else if (codec_flushing) begin
                if (!codec_link_ready) codec_offline_seen <= 1;
                else if (codec_offline_seen) codec_flushing <= 0;
            end
        end
        if (reset || requester_link_reset) begin
            rq_offered <= 0;
            rq_tail_owned <= 0;
        end else begin
            rq_offered <= rq_valid && !rq_ready;
            if (rq_valid && rq_ready) rq_tail_owned <= !rq_last;
        end
    end

    logic submit_valid, submit_ready, result_valid, result_ready, result_slot, result_key;
    logic [31:0] submit_tag, submit_bytes, submit_capacity, result_tag;
    logic [63:0] submit_pts, submit_source, submit_destination, result_pts;
    logic [7:0] result_status;
    logic input_valid, input_ready, input_slot, input_done, input_done_ready, input_done_slot;
    logic [63:0] input_source;
    logic [31:0] input_bytes;
    logic [7:0] input_status;
    logic output_valid, output_ready, output_slot, output_done, output_done_slot, output_done_ready;
    logic [63:0] output_destination;
    logic [31:0] output_bytes;
    logic [7:0] output_status;
    logic codec_valid, codec_slot, codec_ready, codec_done, codec_done_slot, codec_done_ready, codec_result_key;
    logic [31:0] codec_tag, codec_bytes, codec_result_bytes;
    logic [63:0] codec_pts;
    logic [7:0] codec_status, codec_store_status;

    logic next_slot;
    logic [31:0] tx_transferred_bytes;
    logic [31:0] slot_capacity [2], produced_bytes [2], fence_bytes [2];
    wire [32:0] total_codec_bytes = {1'b0,codec_result_bytes} + (CAM5 ? 33'(CAM5_RAW_BYTES) : 33'd0);
    wire [31:0] scheduler_codec_bytes = total_codec_bytes[31:0];
    assign codec_status = codec_store_status != 0 ? 8'd6 :
                          total_codec_bytes[32] || total_codec_bytes > {1'b0,slot_capacity[codec_done_slot]} ? 8'd4 : 8'd0;
    always_ff @(posedge clk) begin
        if (reset || reset_ack) begin
            next_slot <= 0;
            produced_bytes[0] <= 0;
            produced_bytes[1] <= 0;
            fence_bytes[0] <= 0;
            fence_bytes[1] <= 0;
        end else begin
            if (submit_valid && submit_ready) begin
                slot_capacity[next_slot] <= submit_capacity;
                produced_bytes[next_slot] <= 0;
                fence_bytes[next_slot] <= 0;
                next_slot <= !next_slot;
            end
            if (codec_done && codec_done_ready && !quiesce)
                produced_bytes[codec_done_slot] <= scheduler_codec_bytes;
            if (output_done && output_done_ready)
                fence_bytes[output_done_slot] <= CAM5 ? cam5_transferred : tx_transferred_bytes;
        end
    end

    logic source_open_valid, source_open_slot, source_open_ready;
    logic [31:0] source_open_bytes;
    logic source_valid, source_slot, source_last, source_ready;
    logic [INPUT_WIDTH-1:0] source_data;
    logic result_open_valid, result_open_slot, result_open_ready;
    logic [31:0] result_open_tag;
    logic [63:0] result_open_pts;
    logic packet_valid, packet_slot, packet_last, packet_ready;
    logic [RESULT_WIDTH-1:0] packet_data;
    logic result_commit_valid, result_commit_slot, result_commit_ready, stream_commit_ready;
    logic [7:0] result_commit_status;
    wire report_fence = RETURN_RESULT_FENCE && !reset && !quiesce;
    wire fence_can_commit = !report_fence || codec_fence_ready;
    assign codec_fence_valid = report_fence && result_commit_valid && stream_commit_ready;
    assign codec_fence_good = result_commit_status == 0;
    assign result_commit_ready = stream_commit_ready && fence_can_commit;

    logic fill_ready, fill_beat_valid, fill_beat_last, fill_beat_ready, fill_done;
    logic [255:0] fill_beat_data;
    logic [31:0] fill_beat_keep;
    logic [7:0] fill_status, rx_status;
    logic rx_request_ready, rx_beat_valid, rx_beat_last, rx_beat_ready, rx_done_valid, rx_done_slot;
    logic [255:0] rx_beat_data;
    logic [31:0] rx_beat_keep;
    logic rx_terminal, rx_error, rx_inject, rx_inject_ready;
    wire rx_owner_fault = rx_done_valid && rx_done_slot != input_done_slot;
    assign input_ready = rx_request_ready && fill_ready;
    assign input_done = fill_done && rx_terminal;
    assign input_status = rx_error ? 8'd2 : fill_status != 0 ? 8'd3 : 8'd0;

    // A terminal PCIe receive failure may leave the DDR store waiting for
    // an AU tail. Supply an explicitly invalid terminal beat to reject it.
    always_ff @(posedge clk) begin
        if (reset || quiesce || (input_done && input_done_ready)) begin
            rx_terminal <= 0;
            rx_error <= 0;
            rx_inject <= 0;
        end else begin
            if (rx_done_valid) begin
                rx_terminal <= 1;
                rx_error <= rx_status != 0;
                rx_inject <= rx_status != 0;
            end
            if (rx_inject && rx_inject_ready) rx_inject <= 0;
        end
    end

    logic drain_ready, drain_done, drain_done_slot, drain_valid, drain_last;
    logic [7:0] drain_status;
    logic [255:0] drain_data;
    logic [31:0] drain_keep;
    logic tx_request_ready, tx_beat_ready, tx_fence_valid, tx_fence_slot;
    logic [7:0] tx_fence_status;
    logic tx_active, tx_slot, tx_drained, tx_storage_error;
    logic tx_pending, pending_slot;
    logic [31:0] pending_bytes;
    logic [63:0] pending_destination;
    logic dma_tx_request_valid, dma_tx_request_slot, dma_tx_beat_valid, dma_tx_beat_last, dma_tx_store_failed;
    logic [63:0] dma_tx_request_address; logic [31:0] dma_tx_request_bytes;
    logic [255:0] dma_tx_beat_data; logic [31:0] dma_tx_beat_keep;
    logic dma_tx_fence_ready, dma_drain_open_valid, dma_drain_open_slot, dma_drain_ready, dma_drain_done_ready;
    logic [31:0] dma_drain_open_bytes, cam5_transferred;
    if (CAM5) begin : cam5_output
      logic cam5_idle_internal;
      cam5_overlap_control #(.RAW_BYTES(CAM5_RAW_BYTES)) mover (
        .clk, .reset(reset), .quiesce(quiesce || force_stop), .requester_abandoned(requester_abort), .result_store_idle,
        .job_valid(submit_valid && submit_ready), .job_slot(next_slot),
        .job_destination(submit_destination), .job_capacity(submit_capacity),
        .raw_desc_valid, .raw_desc_slot, .raw_desc_ready, .raw_desc_base, .raw_desc_frame_id,
        .raw_release_valid, .raw_release_slot, .raw_release_good, .raw_release_frame_id, .raw_release_ready,
        .raw_cmd_valid, .raw_cmd_ready, .raw_cmd_base, .raw_cmd_id, .raw_abort,
        .raw_data_valid, .raw_data_last, .raw_data, .raw_data_keep, .raw_data_id, .raw_data_ready,
        .raw_cancel_valid, .raw_cancel_ack, .raw_status_valid, .raw_status_good, .raw_status_id, .raw_status_ready,
        .output_valid, .output_slot, .output_done_ready, .output_destination, .output_bytes,
        .output_ready, .output_done, .output_done_slot, .output_status, .output_transferred(cam5_transferred),
        .drain_open_valid(dma_drain_open_valid), .drain_open_slot(dma_drain_open_slot),
        .drain_open_ready(drain_ready), .drain_open_bytes(dma_drain_open_bytes),
        .drain_valid, .drain_last, .drain_data, .drain_keep, .drain_ready(dma_drain_ready),
        .drain_done, .drain_done_slot, .drain_status, .drain_done_ready(dma_drain_done_ready),
        .tx_request_valid(dma_tx_request_valid), .tx_request_slot(dma_tx_request_slot), .tx_request_ready,
        .tx_request_address(dma_tx_request_address), .tx_request_bytes(dma_tx_request_bytes),
        .tx_beat_valid(dma_tx_beat_valid), .tx_beat_last(dma_tx_beat_last), .tx_store_failed(dma_tx_store_failed),
        .tx_beat_data(dma_tx_beat_data), .tx_beat_keep(dma_tx_beat_keep), .tx_beat_ready,
        .tx_fence_valid, .tx_fence_slot, .tx_fence_status, .tx_fence_bytes(tx_transferred_bytes),
        .tx_fence_ready(dma_tx_fence_ready), .idle(cam5_idle_internal), .fault(cam5_fault)
      );
      assign cam5_idle = cam5_idle_internal;
      assign tx_active = 0; assign tx_slot = 0;
    end else begin : legacy_output
      assign cam5_idle = 1; assign cam5_fault = 0; assign cam5_transferred = 0;
      assign {raw_desc_ready,raw_release_valid,raw_release_slot,raw_release_good,raw_release_frame_id,
              raw_cmd_valid,raw_cmd_base,raw_cmd_id,raw_abort,raw_data_ready,raw_cancel_ack,raw_status_ready} = '0;
    wire issue_tx = !force_stop && !quiesce && tx_pending;
    wire enter_tx = issue_tx && drain_ready && tx_request_ready;
    assign output_ready = !force_stop && !quiesce && !tx_pending && !tx_active;

    // Capture a descriptor at the scheduler boundary before inspecting
    // result length or arbitrating the PCIe requester. The store and
    // requester accept the staged command on the same edge.
    always_ff @(posedge clk) begin
        if (reset || force_stop || quiesce || enter_tx) tx_pending <= 0;
        else if (output_valid && output_ready) begin
            tx_pending <= 1;
            {pending_slot, pending_bytes, pending_destination} <=
                {output_slot, output_bytes, output_destination};
        end
    end
    assign output_done = !quiesce && tx_fence_valid && tx_drained && tx_fence_slot == tx_slot;
    assign output_done_slot = tx_slot;
    assign output_status = tx_storage_error ? 8'd6 : tx_fence_status;
    always_ff @(posedge clk) begin
        if (reset || quiesce || (output_done && output_done_ready)) begin
            tx_active <= 0;
            tx_drained <= 0;
            tx_storage_error <= 0;
        end else begin
            if (enter_tx) begin
                tx_active <= 1;
                tx_slot <= pending_slot;
            end
            if (drain_done && tx_active && drain_done_slot == tx_slot) begin
                tx_drained <= 1;
                tx_storage_error <= drain_status != 0;
            end
        end
    end


      assign dma_tx_request_valid = issue_tx && drain_ready;
      assign dma_tx_request_slot = pending_slot;
      assign dma_tx_request_address = pending_destination;
      assign dma_tx_request_bytes = pending_bytes;
      assign dma_tx_beat_valid = drain_valid; assign dma_tx_beat_last = drain_last;
      assign dma_tx_store_failed = quiesce || tx_storage_error;
      assign dma_tx_beat_data = drain_data; assign dma_tx_beat_keep = drain_keep;
      assign dma_tx_fence_ready = quiesce || (output_done && output_done_ready);
      assign dma_drain_open_valid = issue_tx && tx_request_ready;
      assign dma_drain_open_slot = pending_slot; assign dma_drain_open_bytes = pending_bytes;
      assign dma_drain_ready = tx_beat_ready || (tx_fence_valid && tx_fence_status != 0);
      assign dma_drain_done_ready = tx_active && drain_done_slot == tx_slot;
    end

    logic [1:0] s_arvalid;
    logic [1:0] s_arready;
    logic [1:0][63:0] s_araddr;
    logic [1:0][7:0] s_arlen;
    logic [1:0] s_rvalid;
    logic [1:0] s_rready;
    logic [1:0] s_awvalid;
    logic [1:0] s_awready;
    logic [1:0][63:0] s_awaddr;
    logic [1:0][7:0] s_awlen;
    logic [1:0] s_wvalid;
    logic [1:0] s_wready;
    logic [1:0][255:0] s_wdata;
    logic [1:0][31:0] s_wstrb;
    logic [1:0] s_wlast;
    logic [1:0] s_bvalid;
    logic [1:0] s_bready;
    logic [255:0] s_rdata;
    logic [1:0] s_rresp, s_bresp;
    logic s_rlast;
    logic reset_requested;
    logic [31:0] telemetry_epoch, telemetry_read_data;
    logic telemetry_epoch_advance;
    logic telemetry_rx_rq_valid, telemetry_rx_rc_beat, telemetry_rx_rc_terminal;
    wire input_b_fire = s_bvalid[0] && s_bready[0];
    wire input_rq = telemetry_rx_rq_valid && permit_rq;

    // The codec error is qualified by bridge online, which itself depends on
    // the flush requested by this queue. Sample it before requesting a reset.
    // Force-stop still gates the hard PCIe pins immediately.
    always_ff @(posedge clk) begin
        if (reset) reset_requested <= 0;
        else reset_requested <= force_stop || codec_error || input_fault || result_fault ||
                                association_fault || rx_owner_fault || cam5_fault ||
                                (CAM5 && codec_done && codec_done_ready && codec_status != 0);
    end

    queued_codec_cq_cc completer (.reset(reset || requester_link_reset), .quiesce(force_stop), .*);
    queued_codec_bar #(
        .MAX_PACKET_BYTES(PACKET_BYTES + (CAM5 ? CAM5_RAW_BYTES : 0)), .MAX_INPUT_PACKET_BYTES(INPUT_PACKET_BYTES),
        .INPUT_FOURCC(INPUT_FOURCC), .AVC_SELFTEST(AVC_SELFTEST)
    ) bar (
        .platform_ready(bme && memory_ready && codec_link_ready),
        .scheduler_quiesce(quiesce),
        .external_reset_request(reset_requested),
        .result_bytes(produced_bytes[result_slot]), .result_transferred(fence_bytes[result_slot]), .*
    );
    queued_packet_telemetry #(.INPUT_WRITE_BURST_BEATS(INPUT_WRITE_BURST_BEATS)) telemetry (
        .clk, .reset, .telemetry_epoch, .telemetry_epoch_advance, .mmio_address, .telemetry_read_data,
        .dispatch(submit_valid && submit_ready), .dispatch_slot(next_slot), .dispatch_input_bytes(submit_bytes),
        .stage_valid({
            !quiesce && source_valid && source_ready,
            !quiesce && input_b_fire,
            !quiesce && tx_active && tx_fence_valid && tx_fence_slot == tx_slot,
            output_valid && output_ready,
            !quiesce && codec_done && codec_done_ready,
            codec_valid && codec_ready,
            !quiesce && input_done && input_done_ready,
            input_valid && input_ready
        }),
        .stage_slot({
            source_slot, 1'b0, tx_slot, output_slot, codec_done_slot,
            codec_slot, input_done_slot, input_slot
        }),
        .rx_rq_accept(!quiesce && input_rq && rq_ready),
        .rx_rc_beat(!quiesce && telemetry_rx_rc_beat),
        .rx_rc_terminal(!quiesce && telemetry_rx_rc_terminal),
        .rx_rq_wait(!quiesce && input_rq && !rq_ready),
        .rx_ddr_wait(!quiesce && rx_beat_valid && !fill_beat_ready),
        .input_aw_fire(!quiesce && s_awvalid[0] && s_awready[0]),
        .input_w_fire(!quiesce && s_wvalid[0] && s_wready[0]),
        .input_b_fire(!quiesce && input_b_fire),
        .input_aw_wait(!quiesce && s_awvalid[0] && !s_awready[0]),
        .input_w_wait(!quiesce && s_wvalid[0] && !s_wready[0]),
        .input_b_wait(!quiesce && s_bready[0] && !s_bvalid[0]),
        .publish(result_valid && result_ready), .publish_slot(result_slot),
        .publish_tag(result_tag), .publish_output_bytes(produced_bytes[result_slot]),
        .publish_status(result_status)
    );

    codec_descriptor_queue #(
        .MAX_PACKET_BYTES(PACKET_BYTES + (CAM5 ? CAM5_RAW_BYTES : 0)), .MAX_INPUT_PACKET_BYTES(INPUT_PACKET_BYTES)
    ) scheduler (.result_bytes(), .codec_result_bytes(scheduler_codec_bytes), .*);
    codec_stream_slots #(
        .MAX_PACKET_BYTES(PACKET_BYTES), .MAX_INPUT_PACKET_BYTES(INPUT_PACKET_BYTES), .SOURCE_WIDTH(INPUT_WIDTH),
        .RESULT_WIDTH(RESULT_WIDTH)
    ) streams (
        .storage_idle(packet_stores_idle && codec_drained), .protocol_error(association_fault),
        .codec_status(codec_store_status), .av1_key(av1_keyframe),
        .result_valid(packet_valid), .result_slot(packet_slot), .result_last(packet_last),
        .result_ready(packet_ready), .result_data(packet_data),
        .result_commit_valid(result_commit_valid && fence_can_commit),
        .result_commit_ready(stream_commit_ready), .*
    );

    queued_packet_requester #(.MAX_RX_REQUEST(MAX_RX_REQUEST), .READ_WINDOW(READ_WINDOW)) requester (
        .rst(reset || requester_abort), .stop_admission(quiesce), .rc_pending,
        .rx_request_valid(input_valid && fill_ready), .rx_request_slot(input_slot), .rx_request_ready,
        .rx_request_address(input_source), .rx_request_bytes(input_bytes),
        .rx_beat_valid, .rx_beat_last, .rx_beat_ready,
        .rx_beat_data, .rx_beat_keep, .rx_done_valid, .rx_done_slot, .rx_done_ready(1'b1),
        .rx_status, .rx_transferred_bytes(),
        .tx_request_valid(dma_tx_request_valid),
        .tx_request_slot(dma_tx_request_slot), .tx_request_ready,
        .tx_request_address(dma_tx_request_address), .tx_request_bytes(dma_tx_request_bytes),
        .tx_beat_valid(dma_tx_beat_valid), .tx_beat_last(dma_tx_beat_last), .tx_store_failed(dma_tx_store_failed),
        .tx_beat_ready, .tx_beat_data(dma_tx_beat_data), .tx_beat_keep(dma_tx_beat_keep),
        .tx_fence_valid, .tx_fence_slot, .tx_fence_ready(dma_tx_fence_ready),
        .tx_fence_status, .tx_transferred_bytes,
        .rq_data(dma_rq_data), .rq_user(dma_rq_user), .rq_keep(dma_rq_keep),
        .rq_valid(dma_rq_valid), .rq_last(dma_rq_last), .rq_ready(rq_ready && permit_rq),
        .rc_data, .rc_user, .rc_valid(rc_valid && !requester_link_reset), .*
    );

    pcie_rx_fill_stream #(.SKID(RX_FILL_SKID)) rx_fill (
        .clk, .flush(reset || quiesce || (input_done && input_done_ready)), .quiesce,
        .rx_valid(rx_beat_valid), .rx_last(rx_beat_last), .rx_ready(rx_beat_ready),
        .rx_keep(rx_beat_keep), .rx_data(rx_beat_data),
        .inject(rx_inject), .inject_ready(rx_inject_ready),
        .fill_valid(fill_beat_valid), .fill_last(fill_beat_last), .fill_ready(fill_beat_ready),
        .fill_keep(fill_beat_keep), .fill_data(fill_beat_data)
    );

    compressed_input_slots #(
        .CAPACITY_BEATS(INPUT_CAPACITY_BEATS), .BASE(INPUT_BASE), .SLOT_STRIDE(INPUT_SLOT_STRIDE),
        .INPUT_WRITE_BURST_BEATS(INPUT_WRITE_BURST_BEATS),
        .INPUT_READ_BURST_BEATS(INPUT_READ_BURST_BEATS), .SOURCE_WIDTH(INPUT_WIDTH)
    ) input_slots (
        .clk, .reset, .quiesce, .storage_idle(input_store_idle), .read_fault(input_fault),
        .fill_valid(input_valid && rx_request_ready), .fill_slot(input_slot), .fill_ready, .fill_bytes(input_bytes),
        .fill_beat_valid, .fill_beat_last, .fill_beat_ready,
        .fill_beat_data, .fill_beat_keep,
        .fill_done, .fill_done_slot(input_done_slot), .fill_done_ready(rx_terminal && input_done_ready), .fill_status,
        .source_open_valid, .source_open_slot, .source_open_ready, .source_open_bytes,
        .source_valid, .source_slot, .source_last, .source_ready, .source_data,
        .arsize(), .arburst(), .awsize(), .awburst(),
        .arvalid(s_arvalid[0]), .arready(s_arready[0]), .araddr(s_araddr[0]), .arlen(s_arlen[0]),
        .rvalid(s_rvalid[0]), .rready(s_rready[0]), .awvalid(s_awvalid[0]), .awready(s_awready[0]),
        .awaddr(s_awaddr[0]), .awlen(s_awlen[0]), .wvalid(s_wvalid[0]), .wready(s_wready[0]),
        .wdata(s_wdata[0]), .wstrb(s_wstrb[0]), .wlast(s_wlast[0]), .bvalid(s_bvalid[0]),
        .bready(s_bready[0]), .rdata(s_rdata), .rresp(s_rresp), .rlast(s_rlast),
        .bresp(s_bresp)
    );

    compressed_result_slots #(
        .CAPACITY_BEATS(CAPACITY_BEATS), .BASE(RESULT_BASE), .SLOT_STRIDE(SLOT_STRIDE),
        .RESULT_WRITE_BURST_BEATS(RESULT_WRITE_BURST_BEATS), .RESULT_READ_BURST_BEATS(RESULT_READ_BURST_BEATS),
        .RESULT_WIDTH(RESULT_WIDTH)
    ) result_slots (
        .clk, .reset, .quiesce, .storage_idle(result_store_idle), .protocol_error(result_fault),
        .result_open_valid, .result_open_slot, .result_open_ready, .result_open_tag, .result_open_pts,
        .result_valid(packet_valid), .result_slot(packet_slot), .result_last(packet_last),
        .result_ready(packet_ready), .result_data(packet_data),
        .result_commit_valid, .result_commit_slot, .result_commit_ready, .result_commit_status,
        .drain_open_valid(dma_drain_open_valid),
        .drain_open_slot(dma_drain_open_slot), .drain_open_ready(drain_ready), .drain_open_bytes(dma_drain_open_bytes),
        .drain_tag(), .drain_pts(), .drain_valid, .drain_last,
        .drain_ready(dma_drain_ready), .drain_data, .drain_keep,
        .drain_done, .drain_done_slot, .drain_done_ready(dma_drain_done_ready), .drain_status,
        .arsize(), .arburst(), .awsize(), .awburst(),
        .arvalid(s_arvalid[1]), .arready(s_arready[1]), .araddr(s_araddr[1]), .arlen(s_arlen[1]),
        .rvalid(s_rvalid[1]), .rready(s_rready[1]), .awvalid(s_awvalid[1]), .awready(s_awready[1]),
        .awaddr(s_awaddr[1]), .awlen(s_awlen[1]), .wvalid(s_wvalid[1]), .wready(s_wready[1]),
        .wdata(s_wdata[1]), .wstrb(s_wstrb[1]), .wlast(s_wlast[1]), .bvalid(s_bvalid[1]),
        .bready(s_bready[1]), .rdata(s_rdata), .rresp(s_rresp), .rlast(s_rlast),
        .bresp(s_bresp)
    );

    axi_video_dual packet_memory (.clk, .rst(reset), .*);
endmodule

// Preserve the order of PCIe payload beats and the injected failure terminal.
module pcie_rx_fill_stream #(
    parameter bit SKID = 0
) (
    input  logic clk, flush, quiesce,
    input  logic rx_valid, rx_last,
    output logic rx_ready,
    input  logic [31:0] rx_keep,
    input  logic [255:0] rx_data,
    input  logic inject,
    output logic inject_ready,
    output logic fill_valid, fill_last,
    input  logic fill_ready,
    output logic [31:0] fill_keep,
    output logic [255:0] fill_data
);
    wire input_last = inject || rx_last;
    wire [31:0] input_keep = inject ? 32'd0 : rx_keep;
    if (SKID) begin : buffered
        typedef struct packed {
            logic last;
            logic [31:0] keep;
            logic [255:0] data;
        } beat_t;
        beat_t front, skid;
        logic front_valid, skid_valid;
        wire can_accept = !flush && !skid_valid;
        wire accept = can_accept && (inject || rx_valid);
        wire beat_t incoming = {input_last, input_keep, rx_data};

        assign rx_ready = quiesce || (can_accept && !inject);
        assign inject_ready = can_accept;
        assign fill_valid = !flush && front_valid;
        assign {fill_last, fill_keep, fill_data} = front;

        always_ff @(posedge clk) begin
            if (flush) begin
                front_valid <= 0;
                skid_valid <= 0;
            end else if (!front_valid || fill_ready) begin
                if (skid_valid) begin
                    front <= skid;
                    front_valid <= 1;
                    skid_valid <= 0;
                end else begin
                    front_valid <= accept;
                    if (accept) front <= incoming;
                end
            end else if (accept) begin
                skid <= incoming;
                skid_valid <= 1;
            end
        end
    end else begin : direct
        assign rx_ready = quiesce || (fill_ready && !inject);
        assign inject_ready = fill_ready;
        assign fill_valid = inject || rx_valid;
        assign {fill_last, fill_keep, fill_data} = {input_last, input_keep, rx_data};
    end
endmodule
