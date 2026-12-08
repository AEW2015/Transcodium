module hawkeye_pcie_native_mailbox (
    input  wire clk_125m,
    input  wire pcie_refclk, pcie_perst,
    input  wire [7:0] pcie_rx,
    output wire [7:0] pcie_tx,
    output wire pcie_mailbox_clk, pcie_mailbox_reset_n, pcie_legacy_dma_idle,
    output wire [11:0] bar_address,
    output wire bar_write,
    output wire [31:0] bar_writedata,
    input  wire [31:0] bar_readdata,
    output wire core_link, core_bus_master, core_config_valid,
    output wire [15:0] core_requester,
    output wire core_rx_valid, core_rx_sop, core_rx_eop, core_rx_error,
    output wire [255:0] core_rx_tlp,
    output wire hip_tx_ready,
    input wire hip_tx_valid, hip_tx_sop, hip_tx_eop,
    input wire [1:0] hip_tx_empty,
    input wire [255:0] hip_tx_tlp,
    output wire legacy_valid, legacy_sop, legacy_eop,
    output wire [1:0] legacy_empty,
    output wire [255:0] legacy_tlp,
    input wire legacy_issue, bulk_busy
);
    wire core_clk, phy_locked, hip_reset, clear_stream, link_up;
    wire [4:0] ltssm;
    wire [3:0] lane_count;
    wire [1:0] pipe_rate;
    wire tx_valid, tx_ready, tx_sop, tx_eop, rx_valid, rx_sop, rx_eop, rx_error;
    wire [1:0] tx_empty;
    wire [255:0] tx_data, rx_data;
    wire [7:0] rx_bar;
    wire [3:0] cfg_address;
    wire [31:0] cfg_value;

    native_hip endpoint (
        .pld_clk(core_clk),
        .coreclkout_hip(core_clk),
        .refclk(pcie_refclk),
        .npor(pcie_perst),
        .pin_perst(pcie_perst),
        .pld_core_ready(phy_locked),
        .serdes_pll_locked(phy_locked),
        .reset_status(hip_reset),
        .test_in(32'h00000188),
        .simu_mode_pipe(1'b0),
        .dlup(link_up),
        .lane_act(lane_count),
        .ltssmstate(ltssm),
        .tx_st_sop(tx_sop),
        .tx_st_eop(tx_eop),
        .tx_st_err(1'b0),
        .tx_st_valid(tx_valid),
        .tx_st_ready(tx_ready),
        .tx_st_data(tx_data),
        .tx_st_empty(tx_empty),
        .rx_st_sop(rx_sop),
        .rx_st_eop(rx_eop),
        .rx_st_err(rx_error),
        .rx_st_valid(rx_valid),
        .rx_st_ready(1'b1),
        .rx_st_data(rx_data),
        .clr_st(clear_stream),
        .rx_st_bar(rx_bar),
        .rx_st_mask(1'b0),
        .tx_cred_fc_sel(2'b00),
        .sim_pipe_pclk_in('0),
        .sim_pipe_rate(pipe_rate),
        .phystatus0('0),
        .phystatus1('0),
        .phystatus2('0),
        .phystatus3('0),
        .phystatus4('0),
        .phystatus5('0),
        .phystatus6('0),
        .phystatus7('0),
        .rxdata0('0),
        .rxdata1('0),
        .rxdata2('0),
        .rxdata3('0),
        .rxdata4('0),
        .rxdata5('0),
        .rxdata6('0),
        .rxdata7('0),
        .rxdatak0('0),
        .rxdatak1('0),
        .rxdatak2('0),
        .rxdatak3('0),
        .rxdatak4('0),
        .rxdatak5('0),
        .rxdatak6('0),
        .rxdatak7('0),
        .rxelecidle0('0),
        .rxelecidle1('0),
        .rxelecidle2('0),
        .rxelecidle3('0),
        .rxelecidle4('0),
        .rxelecidle5('0),
        .rxelecidle6('0),
        .rxelecidle7('0),
        .rxstatus0('0),
        .rxstatus1('0),
        .rxstatus2('0),
        .rxstatus3('0),
        .rxstatus4('0),
        .rxstatus5('0),
        .rxstatus6('0),
        .rxstatus7('0),
        .rxvalid0('0),
        .rxvalid1('0),
        .rxvalid2('0),
        .rxvalid3('0),
        .rxvalid4('0),
        .rxvalid5('0),
        .rxvalid6('0),
        .rxvalid7('0),
        .rxdataskip0('0),
        .rxdataskip1('0),
        .rxdataskip2('0),
        .rxdataskip3('0),
        .rxdataskip4('0),
        .rxdataskip5('0),
        .rxdataskip6('0),
        .rxdataskip7('0),
        .rxblkst0('0),
        .rxblkst1('0),
        .rxblkst2('0),
        .rxblkst3('0),
        .rxblkst4('0),
        .rxblkst5('0),
        .rxblkst6('0),
        .rxblkst7('0),
        .rxsynchd0('0),
        .rxsynchd1('0),
        .rxsynchd2('0),
        .rxsynchd3('0),
        .rxsynchd4('0),
        .rxsynchd5('0),
        .rxsynchd6('0),
        .rxsynchd7('0),
        .rx_in0(pcie_rx[0]),
        .rx_in1(pcie_rx[1]),
        .rx_in2(pcie_rx[2]),
        .rx_in3(pcie_rx[3]),
        .rx_in4(pcie_rx[4]),
        .rx_in5(pcie_rx[5]),
        .rx_in6(pcie_rx[6]),
        .rx_in7(pcie_rx[7]),
        .tx_out0(pcie_tx[0]),
        .tx_out1(pcie_tx[1]),
        .tx_out2(pcie_tx[2]),
        .tx_out3(pcie_tx[3]),
        .tx_out4(pcie_tx[4]),
        .tx_out5(pcie_tx[5]),
        .tx_out6(pcie_tx[6]),
        .tx_out7(pcie_tx[7]),
        .app_int_sts('0),
        .app_msi_num('0),
        .app_msi_req('0),
        .app_msi_tc('0),
        .pm_auxpwr('0),
        .pm_data('0),
        .pme_to_cr('0),
        .pm_event('0),
        .hpg_ctrler('0),
        .tl_cfg_add(cfg_address),
        .tl_cfg_ctl(cfg_value),
        .cpl_err('0),
        .cpl_pending('0)
    );

    logic reset;
    // Keep the direct HIP capture at its dedicated periphery placement.
    (* preserve, dont_replicate *) logic link_up_sync;
    logic [3:0] cfg_address_sample, cfg_address_prev;
    logic [31:0] cfg_value_sample, cfg_value_prev;
    logic config_valid, bus_master;
    logic [15:0] requester_id;
    always_ff @(posedge core_clk) begin
        reset <= hip_reset || clear_stream;
        link_up_sync <= link_up;
        cfg_address_sample <= cfg_address;
        cfg_value_sample <= cfg_value;
        cfg_address_prev <= cfg_address_sample;
        cfg_value_prev <= cfg_value_sample;
        if (reset || !link_up_sync) begin
            config_valid <= 1'b0;
            bus_master <= 1'b0;
            requester_id <= '0;
        end else if (cfg_address_sample == cfg_address_prev && cfg_value_sample == cfg_value_prev) begin
            case (cfg_address_sample)
                4'h3: bus_master <= cfg_value_sample[10];
                4'hf: begin
                    requester_id <= {cfg_value_sample[12:0], 3'b000};
                    config_valid <= 1'b1;
                end
                default: begin end
            endcase
        end
    end

    assign pcie_mailbox_clk = core_clk;
    assign pcie_mailbox_reset_n = !reset && link_up_sync;

    assign core_link = link_up_sync;
    assign core_bus_master = bus_master;
    assign core_config_valid = config_valid;
    assign core_requester = requester_id;
    assign {core_rx_valid, core_rx_sop, core_rx_eop, core_rx_error, core_rx_tlp} =
           {rx_valid, rx_sop, rx_eop, rx_error, rx_data};
    assign hip_tx_ready = tx_ready;
    assign {tx_valid, tx_sop, tx_eop, tx_empty, tx_data} =
           {hip_tx_valid, hip_tx_sop, hip_tx_eop, hip_tx_empty, hip_tx_tlp};
    hawkeye_native_dma_mailbox application (
        .clk(core_clk), .reset(reset), .link_up(link_up_sync), .bus_master(bus_master),
        .config_valid(config_valid), .requester_id(requester_id),
        .rx_valid(rx_valid), .rx_sop(rx_sop), .rx_eop(rx_eop), .rx_error(rx_error),
        .rx_bar(rx_bar), .rx_data(rx_data), .tx_ready(legacy_issue), .tx_valid(legacy_valid),
        .tx_data(legacy_tlp), .tx_empty(legacy_empty), .tx_sop(legacy_sop), .tx_eop(legacy_eop),
        .block_legacy_dma(bulk_busy),
        .mailbox_address(bar_address), .mailbox_write(bar_write),
        .mailbox_writedata(bar_writedata), .mailbox_readdata(bar_readdata),
        .legacy_dma_idle(pcie_legacy_dma_idle)
    );

    wire tck, tdi, capture_dr, shift_dr, instruction;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION \"FORCED IF ASYNCHRONOUS\"" *)
    logic [14:0] status_meta = '0, status_sync = '0;
    logic [31:0] response = '0;
    always_ff @(posedge tck) begin
        status_meta <= {pcie_perst, link_up, pipe_rate == 2'b11, !reset, pipe_rate, lane_count, ltssm};
        status_sync <= status_meta;
        if (capture_dr)
            response <= instruction ? {17'b0, status_sync} : 32'h48455043;
        else if (shift_dr)
            response <= {tdi, response[31:1]};
    end
    sld_virtual_jtag #(.sld_auto_instance_index("NO"), .sld_instance_index(0), .sld_ir_width(1)) jtag (
        .tck(tck), .tdi(tdi), .tdo(response[0]), .ir_in(instruction), .ir_out(1'b0),
        .virtual_state_cdr(capture_dr), .virtual_state_sdr(shift_dr)
    );
endmodule
