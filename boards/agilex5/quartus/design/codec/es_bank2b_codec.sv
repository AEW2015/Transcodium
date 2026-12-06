// Modular ES Bank 2B EMIF and its calibrated UHD surface path.
module es_bank2b_codec #(parameter bit ENABLE_DMA=0, parameter int DATA_BYTES=8) (
    input  wire clk,
    input  wire hardware_rst,
    input  wire flush,
    input  wire s_valid, s_last,
    input  wire [7:0] s_data,
    output wire s_ready,
    output wire byte_valid, byte_last,
    output wire [7:0] byte_data,
    input  wire byte_ready,
    output wire done_valid,
    input  wire done_ready,
    output wire [7:0] status,
    output wire memory_ready,
    output wire reference_valid, committed_bank, recovery_required, bus_idle,
    output wire [31:0] writes_accepted, reads_returned, writes_retired, commits,
    input  wire [3:0] stats_index,
    output logic [31:0] stats_value,
    input wire stage_command_valid, stage_flush,
    output wire stage_command_ready,
    input wire [23:0] stage_input_offset, stage_output_offset,
    input wire [23:0] stage_input_bytes,
    input wire stage_input_is_prores,
    input wire codec_release_valid,
    output wire codec_release_ready,
    input wire [23:0] codec_release_offset,
    output wire codec_release_done_valid, codec_release_done_ok,
    input wire codec_release_done_ready,

    output wire stage_done_valid,
    input wire stage_done_ready,
    output wire [7:0] stage_done_status,
    output wire [16:0] stage_output_bytes,
    output wire stage_backend_idle,

    input wire dma_mode_requested, dma_memory_idle,
    output wire dma_memory_active, dma_memory_ready, dma_memory_clk, dma_memory_reset,
    input bank2b_axi::request_t dma_request,
    output bank2b_axi::response_t dma_response,

    input  wire         i_ddr4_comp1_refclk_p,
    output wire         o_ddr4_comp1_ck_p, o_ddr4_comp1_ck_n,
    output wire [16:0]  o_ddr4_comp1_a,
    output wire         o_ddr4_comp1_act_n,
    output wire [1:0]   o_ddr4_comp1_ba, o_ddr4_comp1_bg,
    output wire         o_ddr4_comp1_cke, o_ddr4_comp1_cs_n,
    output wire         o_ddr4_comp1_odt, o_ddr4_comp1_reset_n, o_ddr4_comp1_par,
    input  wire         i_ddr4_comp1_alert_n,
    inout  wire [3:0]   io_ddr4_comp1_dqs_p, io_ddr4_comp1_dqs_n,
    inout  wire [31:0]  io_ddr4_comp1_dq,
    input  wire         i_ddr4_comp1_rzq
);
    wire memory_clk, cal_reset, ready_sync_reset;
    wire cal_done, cal_done_memory, controller_ready;
    wire ready_memory = controller_ready && cal_done_memory;

    // The calibration controller stays running across PCIe session flushes.
    altera_reset_synchronizer #(.DEPTH(2), .ASYNC_RESET(1)) reset_calibration (
        .clk, .reset_in(hardware_rst), .reset_out(cal_reset));
    altera_reset_synchronizer #(.DEPTH(2), .ASYNC_RESET(1)) reset_memory_ready (
        .clk(memory_clk), .reset_in(hardware_rst), .reset_out(ready_sync_reset));
    altera_std_synchronizer_nocut #(.depth(3)) calibration_to_memory (
        .clk(memory_clk), .reset_n(!ready_sync_reset), .din(cal_done), .dout(cal_done_memory));
    altera_std_synchronizer_nocut #(.depth(3)) memory_ready_to_codec (
        .clk, .reset_n(!cal_reset), .din(ready_memory), .dout(memory_ready));

    bank2b_axi::request_t codec_request, prores_request, phy_request;
    bank2b_axi::response_t codec_response, prores_response, phy_response;
    wire backend_quiesce, backend_quiesced, scratch_owner, active_codec_flush;
    wire hevc_granted, prores_granted, prores_quiesce, prefer_prores, allow_hevc_pio;
    wire hevc_command_valid, hevc_command_ready, prores_command_valid, prores_command_ready;
    wire hevc_done_valid, hevc_done_ready, prores_done_valid, prores_done_ready;
    wire [7:0] hevc_stage_status, prores_stage_status;
    wire [16:0] hevc_output_bytes, prores_output_bytes;
    wire hevc_stage_idle, prores_stage_idle;
    wire hevc_pio_ready, hevc_recovery, prores_recovery, owner_fault;
    logic held_hevc_reset;

    assign dma_memory_clk=memory_clk;
    assign dma_memory_reset=ready_sync_reset;
    assign dma_memory_ready=dma_memory_active && ready_memory;
    assign backend_quiesce=!hevc_granted || prefer_prores;
    assign s_ready=allow_hevc_pio && hevc_pio_ready;
    assign recovery_required=hevc_recovery || prores_recovery || owner_fault;

    always_ff @(posedge clk) begin
        if(cal_reset) held_hevc_reset<=0;
        else held_hevc_reset<=prefer_prores && prores_granted;
    end
    initial begin
        if (!ENABLE_DMA || DATA_BYTES!=8) $error("The dual codec image requires the eight-byte raster and DMA");
    end

    staged_codec_mode_mux modes (
        .clk,.rst(cal_reset),.flush(stage_flush),.command_valid(stage_command_valid),
        .is_prores(stage_input_is_prores),.command_ready(stage_command_ready),.hevc_granted,.prores_granted,
        .hevc_command_valid,.prores_command_valid,.hevc_command_ready,.prores_command_ready,
        .hevc_done_valid,.prores_done_valid,.hevc_done_ready,.prores_done_ready,
        .hevc_status(hevc_stage_status),.prores_status(prores_stage_status),
        .hevc_bytes(hevc_output_bytes),.prores_bytes(prores_output_bytes),
        .hevc_idle(hevc_stage_idle),.prores_idle(prores_stage_idle),.done_valid(stage_done_valid),
        .done_ready(stage_done_ready),.done_status(stage_done_status),.done_bytes(stage_output_bytes),
        .prefer_prores,.stage_idle(stage_backend_idle),.allow_hevc_pio
    );
    prores_gts_backend prores (
        .clk,.memory_clk,.rst(hardware_rst),.memory_ready(ready_memory),.quiesce(prores_quiesce),
        .stage_flush,.recovery_required(prores_recovery),.stage_backend_idle(prores_stage_idle),
        .stage_command_valid(prores_command_valid),.stage_input_is_prores,.stage_command_ready(prores_command_ready),
        .stage_input_offset,.stage_output_offset,.stage_input_bytes,
        .stage_done_valid(prores_done_valid),.stage_done_ready(prores_done_ready),
        .stage_done_status(prores_stage_status),.stage_output_bytes(prores_output_bytes),
        .codec_release_valid,.codec_release_ready,.codec_release_offset,
        .codec_release_done_valid,.codec_release_done_ok,.codec_release_done_ready,
        .memory_request(prores_request),.memory_response(prores_response)
    );
    bank2b_staged_codec_owner owner (
        .memory_clk,.memory_reset(ready_sync_reset),.clk,.codec_reset(cal_reset),
        .prefer_prores,.dma_mode_requested,.hevc_idle(backend_quiesced),.prores_idle(prores_stage_idle),
        .dma_memory_idle,.hevc_granted,.prores_granted,.prores_quiesce,.dma_memory_active,.protocol_fault(owner_fault),
        .hevc_request(codec_request),.prores_request,.dma_request,
        .hevc_response(codec_response),.prores_response,.dma_response,
        .memory_request(phy_request),.memory_response(phy_response)
    );

    wire decoded_fire, observed_ref_fire, observed_ref_wait, observed_write_wait;
    wire [DATA_BYTES*8-1:0] decoded_pixels, observed_ref_sample;
    codec_ddr_packet_dualclock_owner_with_diag codec (
        .clk,.memory_clk,.rst(hardware_rst || held_hevc_reset),.flush(stage_flush),.memory_ready(ready_memory),
        .command_valid(hevc_command_valid),.command_ready(hevc_command_ready),
        .input_offset(stage_input_offset),.output_offset(stage_output_offset),.input_bytes(stage_input_bytes[16:0]),
        .done_valid(hevc_done_valid),.done_ready(hevc_done_ready),.done_status(hevc_stage_status),
        .output_bytes(hevc_output_bytes),.borrow_memory(),.memory_granted(),.scratch_owner,
        .codec_flush(active_codec_flush),.codec_quiet(),.scratch_quiet(),.reference_valid,
        .backend_quiesce,.backend_idle(bus_idle),.backend_quiesced,.committed_bank,.recovery_required(hevc_recovery),
        .decoded_fire,.observed_ref_fire,.observed_ref_wait,.observed_write_wait,
        .decoded_pixels,.observed_ref_sample,.writes_accepted,.reads_returned,.writes_retired,.commits,
        .pio_flush(flush),.pio_s_valid(s_valid && allow_hevc_pio),.pio_s_last(s_last),.pio_s_data(s_data),.pio_s_ready(hevc_pio_ready),
        .pio_byte_valid(byte_valid),.pio_byte_last(byte_last),.pio_byte_data(byte_data),.pio_byte_ready(byte_ready),
        .pio_done_valid(done_valid),.pio_done_status(status),.pio_done_ready(done_ready),.stage_backend_idle(hevc_stage_idle),
        .memory_request(codec_request),.memory_response(codec_response)
    );

    function automatic logic [31:0] crc_word(input logic [31:0] crc,
                                             input logic [DATA_BYTES*8-1:0] word_data);
        logic [31:0] state;
        state=crc;
        for (int chunk=0;chunk<DATA_BYTES/4;chunk++) begin
            state=state ^ word_data[32*chunk+:32];
            for (int i=0; i<32; i++)
                state=(state>>1) ^ ({32{state[0]}} & 32'hedb88320);
        end
        return state;
    endfunction

    logic [31:0] decoded_crc, reference_crc, last_decoded_crc, last_reference_crc;
    logic [31:0] reference_waits, write_waits, last_reference_waits, last_write_waits;
    wire pio_terminal=done_valid && done_ready;
    wire staged_terminal=hevc_done_valid && hevc_done_ready;
    wire terminal=pio_terminal || staged_terminal;
    wire successful_terminal=(pio_terminal && status==0) || (staged_terminal && hevc_stage_status==0);
    always_ff @(posedge clk) begin
        if (cal_reset || active_codec_flush || terminal) begin
            decoded_crc<='1; reference_crc<='1;
            reference_waits<=0; write_waits<=0;
        end else begin
            if (decoded_fire) decoded_crc<=crc_word(decoded_crc,decoded_pixels);
            if (observed_ref_fire) reference_crc<=crc_word(reference_crc,observed_ref_sample);
            if (observed_ref_wait) reference_waits<=reference_waits+1'b1;
            if (observed_write_wait) write_waits<=write_waits+1'b1;
        end
        if (cal_reset) begin
            last_decoded_crc<=0; last_reference_crc<=0;
            last_reference_waits<=0; last_write_waits<=0;
        end else if (successful_terminal) begin
            last_decoded_crc<=~decoded_crc;
            last_reference_crc<=~reference_crc;
            last_reference_waits<=reference_waits;
            last_write_waits<=write_waits;
        end
    end

    always_comb begin
        case (stats_index)
            0: stats_value={27'b0,recovery_required,memory_ready,bus_idle,reference_valid,committed_bank};
            1: stats_value=writes_accepted;
            2: stats_value=writes_retired;
            3: stats_value=reads_returned;
            4: stats_value=commits;
            5: stats_value=last_decoded_crc;
            6: stats_value=last_reference_crc;
            7: stats_value=last_reference_waits;
            8: stats_value=last_write_waits;
            default: stats_value=0;
        endcase
    end

    wire [31:0] cal_awaddr, cal_araddr, cal_wdata, cal_rdata;
    wire [2:0] cal_awprot, cal_arprot;
    wire [3:0] cal_wstrb;
    wire [1:0] cal_bresp, cal_rresp;
    wire cal_awvalid, cal_awready, cal_arvalid, cal_arready, cal_wvalid, cal_wready;
    wire cal_bvalid, cal_bready, cal_rvalid, cal_rready;

    test_system_calibration calibration (
        .axil_driver_clk(clk), .axil_driver_rst_n(!cal_reset),
        .axil_driver_awaddr(cal_awaddr), .axil_driver_awprot(cal_awprot),
        .axil_driver_awvalid(cal_awvalid), .axil_driver_awready(cal_awready),
        .axil_driver_araddr(cal_araddr), .axil_driver_arprot(cal_arprot),
        .axil_driver_arvalid(cal_arvalid), .axil_driver_arready(cal_arready),
        .axil_driver_wdata(cal_wdata), .axil_driver_wstrb(cal_wstrb),
        .axil_driver_wvalid(cal_wvalid), .axil_driver_wready(cal_wready),
        .axil_driver_bresp(cal_bresp), .axil_driver_bvalid(cal_bvalid), .axil_driver_bready(cal_bready),
        .axil_driver_rdata(cal_rdata), .axil_driver_rresp(cal_rresp),
        .axil_driver_rvalid(cal_rvalid), .axil_driver_rready(cal_rready),
        .cal_done_rst_n(cal_done)
    );

    test_system_emif emif (
        .s0_axi4_clock_out(memory_clk), .s0_axi4_reset_n(controller_ready), .core_init_n(!cal_reset),
        .s0_axi4_awaddr(phy_request.aw.addr), .s0_axi4_awburst(phy_request.aw.burst),
        .s0_axi4_awid(phy_request.aw.id), .s0_axi4_awlen(phy_request.aw.len),
        .s0_axi4_awlock(phy_request.aw.lock), .s0_axi4_awqos(phy_request.aw.qos),
        .s0_axi4_awsize(phy_request.aw.size), .s0_axi4_awvalid(phy_request.aw.valid),
        .s0_axi4_awuser(phy_request.aw.user_bits), .s0_axi4_awprot(phy_request.aw.prot),
        .s0_axi4_awready(phy_response.awready),
        .s0_axi4_araddr(phy_request.ar.addr), .s0_axi4_arburst(phy_request.ar.burst),
        .s0_axi4_arid(phy_request.ar.id), .s0_axi4_arlen(phy_request.ar.len),
        .s0_axi4_arlock(phy_request.ar.lock), .s0_axi4_arqos(phy_request.ar.qos),
        .s0_axi4_arsize(phy_request.ar.size), .s0_axi4_arvalid(phy_request.ar.valid),
        .s0_axi4_aruser(phy_request.ar.user_bits), .s0_axi4_arprot(phy_request.ar.prot),
        .s0_axi4_arready(phy_response.arready),
        .s0_axi4_wdata(phy_request.wdata), .s0_axi4_wstrb(phy_request.wstrb),
        .s0_axi4_wlast(phy_request.wlast), .s0_axi4_wvalid(phy_request.wvalid),
        .s0_axi4_wready(phy_response.wready),
        .s0_axi4_bready(phy_request.bready), .s0_axi4_bid(phy_response.bid),
        .s0_axi4_bresp(phy_response.bresp), .s0_axi4_bvalid(phy_response.bvalid),
        .s0_axi4_rready(phy_request.rready), .s0_axi4_rdata(phy_response.rdata),
        .s0_axi4_rid(phy_response.rid), .s0_axi4_rlast(phy_response.rlast),
        .s0_axi4_rresp(phy_response.rresp), .s0_axi4_rvalid(phy_response.rvalid),
        .s0_axi4lite_clock(clk), .s0_axi4lite_reset_n(!cal_reset),
        // The donor only reads register 0x05000400. Its write address is zero.
        .s0_axi4lite_awaddr(cal_awaddr[26:0]), .s0_axi4lite_awprot(cal_awprot),
        .s0_axi4lite_awvalid(cal_awvalid), .s0_axi4lite_awready(cal_awready),
        .s0_axi4lite_araddr(cal_araddr[26:0]), .s0_axi4lite_arprot(cal_arprot),
        .s0_axi4lite_arvalid(cal_arvalid), .s0_axi4lite_arready(cal_arready),
        .s0_axi4lite_wdata(cal_wdata), .s0_axi4lite_wstrb(cal_wstrb),
        .s0_axi4lite_wvalid(cal_wvalid), .s0_axi4lite_wready(cal_wready),
        .s0_axi4lite_bresp(cal_bresp), .s0_axi4lite_bvalid(cal_bvalid), .s0_axi4lite_bready(cal_bready),
        .s0_axi4lite_rdata(cal_rdata), .s0_axi4lite_rresp(cal_rresp),
        .s0_axi4lite_rvalid(cal_rvalid), .s0_axi4lite_rready(cal_rready),
        .mem_0_cke(o_ddr4_comp1_cke), .mem_0_odt(o_ddr4_comp1_odt), .mem_0_cs_n(o_ddr4_comp1_cs_n),
        .mem_0_a(o_ddr4_comp1_a), .mem_0_ba(o_ddr4_comp1_ba), .mem_0_bg(o_ddr4_comp1_bg),
        .mem_0_act_n(o_ddr4_comp1_act_n), .mem_0_par(o_ddr4_comp1_par),
        .mem_0_dq(io_ddr4_comp1_dq), .mem_0_dqs_t(io_ddr4_comp1_dqs_p), .mem_0_dqs_c(io_ddr4_comp1_dqs_n),
        .mem_0_alert_n(i_ddr4_comp1_alert_n), .mem_0_ck_t(o_ddr4_comp1_ck_p), .mem_0_ck_c(o_ddr4_comp1_ck_n),
        .mem_0_reset_n(o_ddr4_comp1_reset_n), .oct_rzqin_0(i_ddr4_comp1_rzq), .ref_clk(i_ddr4_comp1_refclk_p)
    );
endmodule
