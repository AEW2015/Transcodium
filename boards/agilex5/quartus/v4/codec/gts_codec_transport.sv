// Share the native GTS link between the codec BAR and the DDR DMA requester.
// The exposed AXI port is on memory_clk. A different memory master, if present,
// must share that port through an interconnect that preserves response ownership.
module gts_codec_transport #(parameter bit MANAGE_MEMORY_OWNER=1, PACKED_EGRESS=1) (
    input wire clk, rst, cfg_clk, cfg_rst, link_up,
    input wire shadow_valid, input wire [39:0] shadow_data,
    input wire credit_valid, input wire [18:0] credit_data,
    input wire [15:0] requester_id,
    input wire [127:0] rx_data, input wire [15:0] rx_keep,
    input wire rx_valid, rx_last, output wire rx_ready,
    output wire [127:0] tx_data, output wire [15:0] tx_keep,
    output wire tx_valid, tx_last, input wire tx_ready,
    output wire busy, done, bad_data, bad_tlp, discarded_completion,

    output wire codec_flush, codec_s_valid, codec_s_last,
    output wire [7:0] codec_s_data,
    input wire codec_s_ready,
    input wire codec_byte_valid, codec_byte_last,
    input wire [7:0] codec_byte_data,
    output wire codec_byte_ready,
    input wire codec_done_valid,
    output wire codec_done_ready,
    input wire [7:0] codec_done_status,
    output wire [3:0] codec_stats_index, input wire [31:0] codec_stats_value,

    input wire stage_backend_idle,
    output wire stage_command_valid, stage_flush,
    input wire stage_command_ready,
    output wire [23:0] stage_input_offset, stage_output_offset,
    output wire [23:0] stage_input_bytes,
    output wire stage_input_is_prores,
    input wire stage_done_valid,
    output wire stage_done_ready,
    input wire [7:0] stage_done_status,
    input wire [16:0] stage_output_bytes,
    output wire codec_release_valid,
    input wire codec_release_ready,
    output wire [23:0] codec_release_offset,
    input wire codec_release_done_valid, codec_release_done_ok,
    output wire codec_release_done_ready,

    input wire memory_clk, memory_reset, memory_ready,
    input wire dma_memory_active,
    output wire dma_mode_requested,
    output wire memory_idle, requester_idle, recovery_required, quarantine_fault,
    output wire arlock, awlock, output wire [3:0] arqos, awqos,
    output wire [2:0] arprot, awprot, output wire [13:0] aruser, awuser,
    output wire arvalid, input wire arready, output wire [32:0] araddr,
    output wire [6:0] arid, output wire [7:0] arlen, output wire [2:0] arsize,
    output wire [1:0] arburst, input wire rvalid, output wire rready,
    input wire [6:0] rid, input wire rlast, input wire [1:0] rresp, input wire [255:0] rdata,
    output wire awvalid, input wire awready, output wire [32:0] awaddr,
    output wire [6:0] awid, output wire [7:0] awlen, output wire [2:0] awsize,
    output wire [1:0] awburst, output wire wvalid, input wire wready,
    output wire [255:0] wdata, output wire [31:0] wstrb, output wire wlast,
    input wire bvalid, output wire bready, input wire [6:0] bid, input wire [1:0] bresp
);
    wire pci_master_enabled, dma_register_write;
    wire [4:0] dma_register_index;
    wire [31:0] dma_register_write_data, dma_register_read_data;
    wire permitted=pci_master_enabled && link_up;
    wire codec_idle, dma_mode_active, pio_busy;
    wire stage_locked, aperture_registered, stage_idle_host;
    wire prores_output_blocks_stage;
    wire dma_owns_memory=dma_mode_requested || dma_mode_active;
    wire stage_excludes_dma=stage_locked || !stage_idle_host;
    wire dma_blocks_codec=stage_excludes_dma || prores_output_blocks_stage || (MANAGE_MEMORY_OWNER && dma_owns_memory);
    assign busy=pio_busy || stage_locked;
    packet_cdc_sync stage_idle_to_host (
        .clk(clk),.rst(rst),.async_bit(stage_backend_idle),.synced_bit(stage_idle_host)
    );
    packet_cdc_sync owner_to_host (
        .clk(clk),.rst(rst),.async_bit(dma_memory_active),.synced_bit(dma_mode_active)
    );
    wire [127:0] client_rx_data, bar_tx_data, dma_tx_data;
    wire [15:0] client_rx_keep, bar_tx_keep, dma_tx_keep;
    wire client_rx_last, bar_rx_valid, bar_rx_ready, dma_rx_valid, dma_rx_ready;
    wire bar_tx_valid, bar_tx_last, bar_tx_ready, dma_tx_valid, dma_tx_last, dma_tx_ready;
    wire dma_completion_expected=dma_rx_ready;
    wire [127:0] ingress_data;
    wire [15:0] ingress_keep;
    wire ingress_last, ingress_valid, ingress_ready, ingress_space;
    assign rx_ready=!rst && ingress_space;
    gts_axis_rx_buffer ingress (
        .clk(clk),.rst(rst),.in_data(rx_data),.in_keep(rx_keep),
        .in_last(rx_last),.in_valid(rx_valid),.in_ready(ingress_space),
        .out_data(ingress_data),.out_keep(ingress_keep),.out_last(ingress_last),
        .out_valid(ingress_valid),.out_ready(ingress_ready)
    );
    gts_codec_dma_mux packets (
        .rx_data(ingress_data),.rx_keep(ingress_keep),.rx_last(ingress_last),
        .rx_valid(ingress_valid),.rx_ready(ingress_ready),.*
    );

    gts_codec_application #(.UHD_PROFILE(1),.EXTERNAL_CODEC(1),.DMA_EXTENSION(1),.PACKED_EGRESS(PACKED_EGRESS),.STAGED_CODEC(1)) bar (
        .busy(pio_busy),
        .rx_data(client_rx_data),.rx_keep(client_rx_keep),.rx_valid(bar_rx_valid),
        .rx_last(client_rx_last),.rx_ready(bar_rx_ready),
        .tx_data(bar_tx_data),.tx_keep(bar_tx_keep),.tx_valid(bar_tx_valid),
        .tx_last(bar_tx_last),.tx_ready(bar_tx_ready),.*
    );

    wire [31:0] session_id, cmd_session, cmd_sequence, cmd_length, host_capacity, ddr_capacity;
    wire [63:0] cmd_pts, cmd_host_addr;
    wire [32:0] cmd_ddr_addr;
    wire cmd_valid, cmd_to_host, cmd_eos, cmd_ready;
    wire dma_done_valid, dma_done_ready, done_to_host, done_eos;
    wire [2:0] done_status;
    wire [31:0] done_session, done_sequence, done_length;
    wire [63:0] done_pts;
    wire dma_reset=rst || !link_up;
    wire prores_seal_valid, prores_seal_consume;
    wire [23:0] prores_seal_bytes;
    wire [31:0] prores_seal_session;
    wire prores_output_publish, output_recovery, dma_recovery;
    wire dma_descriptor_permit;
    wire [23:0] prores_output_offset;
    wire [16:0] prores_output_bytes;
    wire [31:0] prores_output_session;
    assign recovery_required=dma_recovery || output_recovery;
    wire stage_register=dma_register_index>=22;
    wire [31:0] dma_only_read_data, stage_read_data;
    assign dma_register_read_data=stage_register ? stage_read_data : dma_only_read_data;
    gts_ddr_dma_csr #(.REQUIRE_MODE(MANAGE_MEMORY_OWNER)) registers (
        .rst(dma_reset),.csr_index(dma_register_index),
        .csr_write(dma_register_write && !stage_register && !stage_excludes_dma),
        .request_idle(requester_idle),
        .csr_wdata(dma_register_write_data),.csr_rdata(dma_only_read_data),
        .done_valid(dma_done_valid),.done_ready(dma_done_ready),.*
    );
    staged_prores_ingress_seal prores_upload (
        .clk,.rst(dma_reset || cfg_rst),.registered_session(aperture_registered && permitted),
        .active_session(session_id),.dma_submit(cmd_valid && cmd_ready),.dma_to_host(cmd_to_host || cmd_eos),
        .dma_ddr_offset(cmd_ddr_addr[23:0]),.dma_input_bytes(cmd_length[24:0]),
        .dma_sequence(cmd_sequence),.dma_session(cmd_session),.dma_done(dma_done_valid && dma_done_ready),
        .dma_status(done_to_host || done_eos ? 3'd7 : done_status),
        .dma_done_bytes(done_length[24:0]),.dma_done_sequence(done_sequence),
        .dma_done_session(done_session),.seal_valid(prores_seal_valid),.seal_bytes(prores_seal_bytes),
        .seal_session(prores_seal_session),.seal_consume(prores_seal_consume)
    );
    staged_prores_output_lease prores_result (
        .host_clk(clk),.codec_clk(cfg_clk),.flush_async(dma_reset || cfg_rst),
        .publish(prores_output_publish),.publish_offset(prores_output_offset),
        .publish_bytes(prores_output_bytes),.publish_session(prores_output_session),
        .blocks_stage(prores_output_blocks_stage),.descriptor_allowed(dma_descriptor_permit),
        .dma_submit(cmd_valid && cmd_ready),.dma_to_host(cmd_to_host),.dma_eos(cmd_eos),
        .dma_offset(cmd_ddr_addr[23:0]),.dma_bytes(cmd_length),.dma_session(cmd_session),.dma_sequence(cmd_sequence),
        .dma_done(dma_done_valid && dma_done_ready),.dma_done_to_host(done_to_host),.dma_status(done_status),
        .dma_done_bytes(done_length),.dma_done_session(done_session),.dma_done_sequence(done_sequence),
        .recovery_required(output_recovery),.*
    );
    gts_staged_codec_csr #(.ENABLE_PRORES(1)) stage_registers (
        .host_clk(clk),.codec_clk(cfg_clk),.flush_async(dma_reset || cfg_rst),
        .registered_session(aperture_registered && permitted),.pio_quiet(codec_idle),
        .dma_quiet(!dma_owns_memory && requester_idle && stage_idle_host && !prores_output_blocks_stage),
        .csr_index(dma_register_index),.csr_write(dma_register_write && stage_register),
        .csr_wdata(dma_register_write_data),.csr_rdata(stage_read_data),.*
    );
    gts_packet_ddr_dma dma (
        .host_clk(clk),.flush_async(dma_reset),.pcie_reset(dma_reset),
        .recovery_required(dma_recovery),
        .host_active(),.memory_active(),
        .done_valid(dma_done_valid),.done_ready(dma_done_ready),
        .rx_data(client_rx_data),.rx_keep(client_rx_keep),.rx_valid(dma_rx_valid),
        .rx_last(client_rx_last),.rx_ready(dma_rx_ready),
        .tx_data(dma_tx_data),.tx_keep(dma_tx_keep),.tx_valid(dma_tx_valid),
        .tx_last(dma_tx_last),.tx_ready(dma_tx_ready),.*
    );
endmodule
