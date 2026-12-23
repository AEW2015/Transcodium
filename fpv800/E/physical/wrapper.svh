// Inserted into bridge_top_x4 so the vendor controller, PLL and clock paths
// retain the tester hierarchy. No AXI path to host DRAM exists.
    wire ddr_app_reset_n, ddr_fault;
    wire osc_clk_90, apb_clk_90, axi_clk, user_pll_lock;
    wire controller_pll_lock, controller_sclk, controller_irq;
    wire controller_init_done, controller_trn_err;

    // Per-transfer LPC7 resets do not retrain memory. Dropping PERST,
    // endpoint application reset or the physical button resets the controller,
    // both FIFO ends and the AXI bridge. No sticky fault drives its own reset.
    wire board_reset_n = button_reset_n && perst_n && ddr_app_reset_n;
    wire user_clocks_ready = board_reset_n && user_pll_lock;
    osc0 u_osc0 (.hf_out_en_i(1'b1), .hf_clk_out_o(osc_clk_90));
    pll_aclk_pclk u_aclk_pclk (
        .clki_i(osc_clk_90), .rstn_i(button_reset_n),
        .clkop_o(axi_clk), .clkos_o(apb_clk_90), .lock_o(user_pll_lock));

    (* async_reg="true", syn_preserve=1 *) logic [3:0] axi_rst_pipe, apb_rst_pipe, sclk_rst_pipe;
    always_ff @(posedge axi_clk or negedge user_clocks_ready)
        if (!user_clocks_ready) axi_rst_pipe <= 0;
        else axi_rst_pipe <= {axi_rst_pipe[2:0],1'b1};
    always_ff @(posedge apb_clk_90 or negedge user_clocks_ready)
        if (!user_clocks_ready) apb_rst_pipe <= 0;
        else apb_rst_pipe <= {apb_rst_pipe[2:0],1'b1};
    always_ff @(posedge controller_sclk or negedge board_reset_n)
        if (!board_reset_n) sclk_rst_pipe <= 0;
        else sclk_rst_pipe <= {sclk_rst_pipe[2:0],1'b1};
    wire ddr_reset_n = axi_rst_pipe[3];
    wire apb_reset_n = apb_rst_pipe[3];
    wire sclk_reset_n = sclk_rst_pipe[3];

    wire apb_penable, apb_psel, apb_pwrite, apb_pready, apb_pslverr;
    wire [11:0] apb_paddr;
    wire [31:0] apb_pwdata, apb_prdata, apb_status;
    wire [7:0] apb_phase;
    wire apb_started, apb_error, apb_timeout;
    lpddr4_apb_init_debug u_apb_init_debug (
        .clk_i(apb_clk_90), .reset_n_i(apb_reset_n),
        .pll_lock_i(controller_pll_lock), .init_done_i(controller_init_done),
        .trn_err_i(controller_trn_err),
        .apb_penable_o(apb_penable), .apb_psel_o(apb_psel),
        .apb_pwrite_o(apb_pwrite), .apb_paddr_o(apb_paddr),
        .apb_pwdata_o(apb_pwdata), .apb_pready_i(apb_pready),
        .apb_pslverr_i(apb_pslverr), .apb_prdata_i(apb_prdata),
        .phase_o(apb_phase), .status_reg_o(apb_status),
        .int_status_reg_o(), .clk_change_reg_o(), .started_o(apb_started),
        .apb_error_o(apb_error), .timeout_o(apb_timeout));

    // Register the multi-bit APB predicate before synchronizing it. Require
    // all five training flags, no reported error, PLL lock and live init_done.
    logic apb_complete;
    always_ff @(posedge apb_clk_90 or negedge apb_reset_n)
        if (!apb_reset_n) apb_complete <= 0;
        else apb_complete <= apb_started && apb_phase==8'h11 && !apb_error &&
             !apb_timeout && apb_status[4:0]==5'h1f && apb_status[11:8]==0;
    (* async_reg="true", syn_preserve=1 *) logic [2:0] axi_init_sync, axi_ctrl_pll_sync;
    (* async_reg="true", syn_preserve=1 *) logic [2:0] axi_trn_err_sync, axi_apb_sync;
    always_ff @(posedge axi_clk or negedge ddr_reset_n) begin
        if (!ddr_reset_n) begin
            axi_init_sync <= 0;
            axi_ctrl_pll_sync <= 0;
            axi_trn_err_sync <= 0;
            axi_apb_sync <= 0;
        end else begin
            axi_init_sync <= {axi_init_sync[1:0],controller_init_done};
            axi_ctrl_pll_sync <= {axi_ctrl_pll_sync[1:0],controller_pll_lock};
            axi_trn_err_sync <= {axi_trn_err_sync[1:0],controller_trn_err};
            axi_apb_sync <= {axi_apb_sync[1:0],apb_complete};
        end
    end
    wire ddr_trained = axi_init_sync[2] && axi_ctrl_pll_sync[2] &&
                       !axi_trn_err_sync[2] && axi_apb_sync[2];

    lpddr4_mc u_lpddr4_mc (
        .pll_refclk_i(ddr_100mhz_i), .pll_rst_n_i(board_reset_n),
        .areset_n_i(ddr_reset_n), .aclk_i(axi_clk),
        .rst_n_i(sclk_reset_n), .pclk_i(apb_clk_90), .preset_n_i(apb_reset_n),
        .pll_lock_o(controller_pll_lock), .sclk_o(controller_sclk), .irq_o(controller_irq),
        .init_done_o(controller_init_done), .trn_err_o(controller_trn_err),
        .apb_penable_i(apb_penable), .apb_psel_i(apb_psel), .apb_pwrite_i(apb_pwrite),
        .apb_paddr_i(apb_paddr), .apb_pwdata_i(apb_pwdata), .apb_pready_o(apb_pready),
        .apb_pslverr_o(apb_pslverr), .apb_prdata_o(apb_prdata),
        // AXI_PORTS
        .ddr_ck_o, .ddr_cke_o, .ddr_cs_o, .ddr_ca_o, .ddr_reset_n_o,
        .ddr_dq_io, .ddr_dqs_io, .ddr_dmi_io);
