`define CENTER_DP13
`define SWITCH13
`define DIST10
`define SYNTHESIS
`define PIPE13
`define PRIMITIVE13
module bridge_top #(
    parameter integer LANES = 1,
    parameter integer WIDE_DMA = 0
) (
    input  wire       refclk_p, refclk_n,
    input  wire [LANES-1:0] rx_p, rx_n,
    output wire [LANES-1:0] tx_p, tx_n,
    input  wire [LANES-1:0] refret, rext,
    input  wire       osc_125, perst_n, button_reset_n,
    output wire axi_clk, apb_clk,
    input wire ddr_reset_n, ddr_trained,
    output wire ddr_fault, ddr_app_reset_n,
    output wire  axi_arvalid,
    output wire [3:0] axi_arid,
    output wire [7:0] axi_arlen,
    output wire [1:0] axi_arburst,
    output wire [29:0] axi_araddr,
    output wire [3:0] axi_arqos,
    output wire [2:0] axi_arsize,
    input wire  axi_arready,
    input wire [255:0] axi_rdata,
    input wire [1:0] axi_rresp,
    input wire [3:0] axi_rid,
    input wire  axi_rvalid,
    input wire  axi_rlast,
    output wire  axi_rready,
    output wire  axi_awvalid,
    output wire [3:0] axi_awid,
    output wire [7:0] axi_awlen,
    output wire [1:0] axi_awburst,
    output wire [29:0] axi_awaddr,
    output wire [3:0] axi_awqos,
    output wire [2:0] axi_awsize,
    input wire  axi_awready,
    output wire  axi_wvalid,
    output wire [255:0] axi_wdata,
    output wire [31:0] axi_wstrb,
    output wire  axi_wlast,
    input wire  axi_wready,
    input wire  axi_bvalid,
    output wire  axi_bready,
    input wire [1:0] axi_bresp,
    input wire [3:0] axi_bid,
    output wire       link_led_n
);
    wire clk250, clk_codec, pll_locked;
    pll_250 application_pll (
        .clki_i(osc_125), .rstn_i(button_reset_n),
        .clkop_o(clk250), .clkos_o(apb_clk), .clkos2_o(clk_codec), .lock_o(pll_locked)
    );

    wire endpoint_perst_n = perst_n & pll_locked;
    wire endpoint_user_reset_n = button_reset_n & pll_locked;
    wire reset_n = endpoint_perst_n & endpoint_user_reset_n;
    (* syn_preserve = 1 *) reg [1:0] reset250;
    always @(posedge clk250 or negedge reset_n)
        if (!reset_n) reset250 <= 2'b00;
        else          reset250 <= {reset250[0], 1'b1};

    wire physical_up, data_link_up, transaction_up;
    assign link_led_n = ~(physical_up & data_link_up & transaction_up);

    wire rx_ready, rx_valid, rx_sop, rx_eop, rx_err;
    wire [1:0] rx_sel;
    wire [12:0] rx_command;
    wire [31:0] rx_data, tx_data;
    wire [3:0] tx_parity;
    wire tx_valid, tx_sop, tx_eop, tx_ready;
    wire grant_valid, grant_ready, grant_sop, grant_eop;
    wire [31:0] grant_data;
    wire [3:0] grant_parity;
    wire cfg_valid, cfg_ready;
    wire credit_init, credit_return;
    wire [11:0] credit_nh;
    wire bar_rx_ready, bar_tx_valid, bar_tx_sop, bar_tx_eop;
    wire dma_tx_valid, dma_tx_sop, dma_tx_eop;
    wire [31:0] bar_tx_data, dma_tx_data, bar_read_data, bar_write_data;
    wire [3:0] bar_tx_parity, dma_tx_parity;
    wire [9:0] bar_addr;
    wire bar_write;
    wire [31:0] cfg_read_data;
    wire [1:0] cfg_read_done;
    wire [15:0] bar_cfg_data;
    wire bar_cfg_done;

    wire lmmi_clk, lmmi_reset_n;
    wire native_rx_ready, native_rx_valid, native_rx_sop, native_rx_eop, native_rx_err;
    wire [1:0] native_rx_sel;
    wire [12:0] native_rx_command;
    wire [LANES*32-1:0] native_rx_data, native_tx_data;
    wire [LANES*4-1:0] native_tx_parity;
    wire native_tx_ready, native_tx_valid, native_tx_sop, native_tx_eop;
    wire app_reset_n;
    assign ddr_app_reset_n = app_reset_n && pll_locked;
    assign axi_clk = clk_codec;

    generate if (LANES == 4) begin : wide
        reg lmmi_reset;
        OSCA #(.HF_CLK_DIV("9")) oscillator (
            .HFOUTEN(1'b1), .HFSDSCEN(1'b0), .HFCLKOUT(lmmi_clk),
            .LFCLKOUT(), .HFCLKCFG(), .HFSDCOUT()
        );
        always @(posedge lmmi_clk or negedge perst_n)
            if (!perst_n) lmmi_reset <= 1'b0;
            else          lmmi_reset <= 1'b1;
        assign lmmi_reset_n = lmmi_reset;

        wire wide_rx_ready, wide_rx_valid, wide_rx_sop, wide_rx_eop, wide_rx_bad;
        wire [1:0] wide_rx_kind;
        wire wide_rx_bar0;
        wire [127:0] wide_rx_data;
        wire control_rx_ready, engine_rx_ready;
        wire wide_completion = WIDE_DMA && wide_rx_kind == 2;
        assign wide_rx_ready = wide_completion ? engine_rx_ready : control_rx_ready;
        tlp_beat_queue #(.WIDTH(134), .NATIVE_READY(WIDE_DMA)) wide_receive (
            .clk(clk250), .rst_n(app_reset_n),
            .in_ready(native_rx_ready), .in_ready_next(), .in_valid(native_rx_valid),
            .in_beat({native_rx_sop, native_rx_eop, native_rx_err, native_rx_sel,
                      native_rx_command[0], native_rx_data}),
            .out_ready(wide_rx_ready), .out_valid(wide_rx_valid),
            .out_beat({wide_rx_sop, wide_rx_eop, wide_rx_bad, wide_rx_kind,
                       wide_rx_bar0, wide_rx_data})
        );
        tlp_unpack_x4 rx_adapter (
            .clk(clk250), .rst_n(app_reset_n),
            .in_ready(control_rx_ready), .in_valid(wide_rx_valid && !wide_completion),
            .in_sop(wide_rx_sop), .in_eop(wide_rx_eop), .in_bad(wide_rx_bad),
            .in_kind(wide_rx_kind), .in_bar0(wide_rx_bar0), .in_data(wide_rx_data),
            .out_ready(rx_ready), .out_valid(rx_valid), .out_sop(rx_sop), .out_eop(rx_eop),
            .out_bad(rx_err), .out_kind(rx_sel), .out_bar0(rx_command[0]), .out_data(rx_data)
        );
        assign rx_command[12:1] = 12'b0;
        wire wide_tx_ready, wide_tx_valid, wide_tx_sop, wide_tx_eop;
        wire [127:0] wide_tx_data;
        wire [15:0] wide_tx_parity;
        wire packed_ready, packed_valid, packed_sop, packed_eop;
        wire [127:0] packed_data;
        wire [15:0] packed_parity;
        tlp_pack_x4 tx_adapter (
            .clk(clk250), .rst_n(app_reset_n),
            .in_ready(tx_ready), .in_valid(tx_valid), .in_sop(tx_sop), .in_eop(tx_eop),
            .in_data(tx_data), .in_parity(tx_parity),
            .out_ready(packed_ready), .out_valid(packed_valid),
            .out_sop(packed_sop), .out_eop(packed_eop),
            .out_data(packed_data), .out_parity(packed_parity)
        );

        if (WIDE_DMA) begin : fast
            wire dma_ready, dma_valid, dma_sop, dma_eop;
            wire [127:0] dma_data;
            wire staged_ready, staged_valid, staged_sop, staged_eop;
            wire [127:0] staged_data;
            wire [15:0] staged_parity;
            reg [1:0] held_source;
            wire choose_bar = held_source == 1 || (held_source == 0 && packed_valid);

            dma_bench_wide engine (
                .axi_clk,
                .ddr_reset_n,
                .ddr_trained,
                .ddr_fault,
                .axi_arvalid,
                .axi_arid,
                .axi_arlen,
                .axi_arburst,
                .axi_araddr,
                .axi_arqos,
                .axi_arsize,
                .axi_arready,
                .axi_rdata,
                .axi_rresp,
                .axi_rid,
                .axi_rvalid,
                .axi_rlast,
                .axi_rready,
                .axi_awvalid,
                .axi_awid,
                .axi_awlen,
                .axi_awburst,
                .axi_awaddr,
                .axi_awqos,
                .axi_awsize,
                .axi_awready,
                .axi_wvalid,
                .axi_wdata,
                .axi_wstrb,
                .axi_wlast,
                .axi_wready,
                .axi_bvalid,
                .axi_bready,
                .axi_bresp,
                .axi_bid,
                .codec_clk(clk_codec),
                .clk(clk250), .rst_n(app_reset_n), .credit_reset_n(reset250[1]),
                .bar_write(bar_write), .bar_addr(bar_addr),
                .bar_write_data(bar_write_data), .bar_read_data(bar_read_data),
                .credit_init(credit_init), .credit_return(credit_return), .credit_nh(credit_nh),
                .rx_valid(wide_rx_valid && wide_completion), .rx_ready(engine_rx_ready), .rx_sop(wide_rx_sop),
                .rx_eop(wide_rx_eop), .rx_bad(wide_rx_bad), .rx_data(wide_rx_data),
                .tx_ready(dma_ready), .tx_valid(dma_valid), .tx_sop(dma_sop),
                .tx_eop(dma_eop), .tx_data(dma_data)
            );
            tlp_beat_queue #(.WIDTH(130)) dma_stage (
                .clk(clk250), .rst_n(app_reset_n),
                .in_ready(dma_ready), .in_ready_next(), .in_valid(dma_valid),
                .in_beat({dma_sop, dma_eop, dma_data}),
                .out_ready(staged_ready), .out_valid(staged_valid),
                .out_beat({staged_sop, staged_eop, staged_data})
            );
            for (genvar byte_index = 0; byte_index < 16; byte_index = byte_index + 1)
                assign staged_parity[byte_index] = ^staged_data[byte_index*8+:8];
            assign packed_ready = choose_bar && wide_tx_ready;
            assign staged_ready = !choose_bar && wide_tx_ready;
            assign {wide_tx_valid, wide_tx_sop, wide_tx_eop, wide_tx_parity, wide_tx_data} =
                   choose_bar ? {packed_valid, packed_sop, packed_eop, packed_parity, packed_data} :
                                {staged_valid, staged_sop, staged_eop, staged_parity, staged_data};
            always @(posedge clk250) begin
                if (!app_reset_n)
                    held_source <= 0;
                else if (wide_tx_valid)
                    held_source <= wide_tx_ready && wide_tx_eop ? 2'd0 :
                                   choose_bar ? 2'd1 : 2'd2;
            end
        end else begin : compatible
            assign engine_rx_ready = 1'b1;
            assign packed_ready = wide_tx_ready;
            assign {wide_tx_valid, wide_tx_sop, wide_tx_eop, wide_tx_parity, wide_tx_data} =
                   {packed_valid, packed_sop, packed_eop, packed_parity, packed_data};
        end

        tlp_beat_queue #(.WIDTH(146), .NATIVE_READY(1), .TX_QUEUE(1)) wide_transmit (
            .clk(clk250), .rst_n(app_reset_n),
            .in_ready(wide_tx_ready), .in_ready_next(), .in_valid(wide_tx_valid),
            .in_beat({wide_tx_sop, wide_tx_eop, wide_tx_parity, wide_tx_data}),
            .out_ready(native_tx_ready), .out_valid(native_tx_valid),
            .out_beat({native_tx_sop, native_tx_eop, native_tx_parity, native_tx_data})
        );
    end else begin : narrow
        assign {lmmi_clk, lmmi_reset_n} = 2'b0;
        assign native_rx_ready = rx_ready;
        assign {rx_valid, rx_sop, rx_eop, rx_err, rx_sel, rx_command, rx_data} =
               {native_rx_valid, native_rx_sop, native_rx_eop, native_rx_err,
                native_rx_sel, native_rx_command, native_rx_data};
        assign tx_ready = native_tx_ready;
        assign {native_tx_valid, native_tx_sop, native_tx_eop, native_tx_parity, native_tx_data} =
               {tx_valid, tx_sop, tx_eop, tx_parity, tx_data};
    end endgenerate

    pcie_ep endpoint (
        .refclkp_i(refclk_p), .refclkn_i(refclk_n),
        .link0_rxp_i(rx_p), .link0_rxn_i(rx_n),
        .link0_txp_o(tx_p), .link0_txn_o(tx_n),
        .refret_i({{(4-LANES){1'b0}}, refret}), .rext_i({{(4-LANES){1'b0}}, rext}),
        .sys_clk_i(clk250),
        .acjtag_mode_i(1'b0), .use_refmux_i(1'b0), .sd_pll_refclk_i(1'b0),
        .diffioclksel_i(1'b0), .clksel_i(2'b00), .link0_aux_clk_i(1'b0),
        .link0_perst_n_i(endpoint_perst_n), .link0_rst_usr_n_i(endpoint_user_reset_n),
        .link0_clk_usr_o(), .link0_pl_link_up_o(physical_up),
        .link0_dl_link_up_o(data_link_up), .link0_tl_link_up_o(transaction_up),
        .link0_user_aux_power_detected_i(1'b0), .link0_user_transactions_pending_i(1'b0),
        .link0_rx_credit_init_i(1'b1), .link0_rx_credit_nh_i(12'b0),
        .link0_rx_credit_nh_inf_i(1'b1), .link0_rx_credit_return_i(1'b1),
        .link0_tx_credit_init_o(credit_init), .link0_tx_credit_return_o(credit_return),
        .link0_tx_credit_nh_o(credit_nh),
        .link0_rx_ready_i(native_rx_ready), .link0_rx_valid_o(native_rx_valid),
        .link0_rx_sel_o(native_rx_sel), .link0_rx_cmd_data_o(native_rx_command),
        .link0_rx_sop_o(native_rx_sop), .link0_rx_eop_o(native_rx_eop),
        .link0_rx_err_ecrc_o(native_rx_err), .link0_rx_data_o(native_rx_data),
        .link0_rx_datap_o(), .link0_rx_f_o(),
        .link0_tx_ready_o(native_tx_ready), .link0_tx_valid_i(native_tx_valid),
        .link0_tx_sop_i(native_tx_sop), .link0_tx_eop_i(native_tx_eop), .link0_tx_eop_n_i(1'b0),
        .link0_tx_data_i(native_tx_data), .link0_tx_datap_i(native_tx_parity),
        .ucfg_link_i(1'b0), .ucfg_valid_i(cfg_valid), .ucfg_wr_rd_n_i(1'b0),
        .ucfg_addr_i(10'h05f), .ucfg_f_i(3'b0), .ucfg_wr_be_i(4'b0),
        .ucfg_wr_data_i(32'b0), .ucfg_rd_data_o(cfg_read_data),
        .ucfg_rd_done_o(cfg_read_done), .ucfg_ready_o(cfg_ready),
        .usr_lmmi_clk_i(lmmi_clk), .usr_lmmi_resetn_i(lmmi_reset_n),
        .usr_lmmi_request_i(5'b0), .usr_lmmi_wr_rdn_i(1'b0),
        .usr_lmmi_offset_i(17'b0), .usr_lmmi_wdata_i(32'b0),
        .usr_lmmi_rdata_o(), .usr_lmmi_rdata_valid_o(), .usr_lmmi_ready_o()
    );

    wire rx_reset_n;
    generate if (WIDE_DMA) begin : cfg_response
        reg rx_reset_q /* synthesis syn_preserve=1 */;
        always @(posedge clk250) rx_reset_q <= reset250[1] && transaction_up;
        assign rx_reset_n = rx_reset_q;
        reg reset_q;
        reg [15:0] data_q;
        reg done_q;
        always @(posedge clk250) begin
            reset_q <= reset250[1] && transaction_up;
            data_q <= cfg_read_data[15:0];
            done_q <= app_reset_n && cfg_read_done[0];
        end
        assign app_reset_n = reset_q;
        assign {bar_cfg_done, bar_cfg_data} = {done_q, data_q};
    end else begin : cfg_direct
        assign rx_reset_n = app_reset_n;
        reg link_active;
        always @(posedge clk250) link_active <= transaction_up;
        assign app_reset_n = reset250[1] && link_active;
        assign {bar_cfg_done, bar_cfg_data} = {cfg_read_done[0], cfg_read_data[15:0]};
    end endgenerate

    // Register the grant and hold it through EOP and any source bubbles.
    localparam [1:0] TX_IDLE = 0, TX_BAR = 1, TX_DMA = 2;
    reg [1:0] tx_owner;
    wire bar_granted = tx_owner == TX_BAR;
    wire dma_granted = tx_owner == TX_DMA;
    always @(posedge clk250) begin
        if (!app_reset_n) tx_owner <= TX_IDLE;
        else if (tx_owner == TX_IDLE) begin
            if (bar_tx_valid)      tx_owner <= TX_BAR;
            else if (dma_tx_valid) tx_owner <= TX_DMA;
        end else if (grant_valid && grant_ready && grant_eop) tx_owner <= TX_IDLE;
    end
    assign grant_valid = (dma_granted && dma_tx_valid) || (bar_granted && bar_tx_valid);
    assign grant_sop = dma_granted ? dma_tx_sop : bar_tx_sop;
    assign grant_eop = dma_granted ? dma_tx_eop : bar_tx_eop;
    assign grant_data = dma_granted ? dma_tx_data : bar_tx_data;
    assign grant_parity = dma_granted ? dma_tx_parity : bar_tx_parity;
    tlp_beat_queue transmit (
        .clk(clk250), .rst_n(app_reset_n),
        .in_ready(grant_ready), .in_ready_next(), .in_valid(grant_valid),
        .in_beat({grant_sop, grant_eop, grant_parity, grant_data}),
        .out_ready(tx_ready), .out_valid(tx_valid),
        .out_beat({tx_sop, tx_eop, tx_parity, tx_data})
    );

    wire app_rx_valid, app_rx_sop, app_rx_eop, app_rx_err, app_rx_bar0;
    wire [1:0] app_rx_sel;
    wire [31:0] app_rx_data;
    wire rx_completion = app_rx_sel == 2'd2;
    wire receive_ready, receive_ready_next;
    wire app_rx_ready = rx_completion || bar_rx_ready;
    // Readiness predicts whether the FIFO will have space on the next
    // edge. The ingress register holds an accepted beat when it fills.
    reg ingress_valid, rx_ready_q;
    reg [37:0] ingress_beat;
    assign rx_ready = rx_ready_q;
    always @(posedge clk250) begin
        rx_ready_q <= rx_reset_n && receive_ready_next;
        if (!rx_reset_n) ingress_valid <= 0;
        else if (rx_ready_q) ingress_valid <= rx_valid;
        else if (receive_ready) ingress_valid <= 0;
        if (rx_ready_q)
            ingress_beat <= {rx_sop, rx_eop, rx_err, rx_sel, rx_command[0], rx_data};
    end
    tlp_beat_queue receive (
        .clk(clk250), .rst_n(app_reset_n),
        .in_ready(receive_ready), .in_ready_next(receive_ready_next), .in_valid(ingress_valid),
        .in_beat(ingress_beat),
        .out_ready(app_rx_ready), .out_valid(app_rx_valid),
        .out_beat({app_rx_sop, app_rx_eop, app_rx_err, app_rx_sel, app_rx_bar0, app_rx_data})
    );

    dma_bar control (
        .clk(clk250), .rst_n(app_reset_n),
        .rx_ready(bar_rx_ready), .rx_valid(app_rx_valid && !rx_completion), .rx_sop(app_rx_sop),
        .rx_eop(app_rx_eop), .rx_bad(app_rx_err), .rx_kind(app_rx_sel),
        .rx_bar0(app_rx_bar0), .rx_data(app_rx_data),
        .tx_ready(grant_ready && bar_granted), .tx_valid(bar_tx_valid),
        .tx_sop(bar_tx_sop), .tx_eop(bar_tx_eop), .tx_data(bar_tx_data), .tx_parity(bar_tx_parity),
        .cfg_valid(cfg_valid), .cfg_ready(cfg_ready),
        .cfg_done(bar_cfg_done), .cfg_data(bar_cfg_data),
        .bar_addr(bar_addr), .bar_read_data(bar_read_data),
        .bar_write(bar_write), .bar_write_data(bar_write_data)
    );

    generate if (!WIDE_DMA) begin : compat_dma
    dma_bench dma (
        .clk(clk250), .rst_n(app_reset_n), .credit_reset_n(reset250[1]), .bar_write(bar_write),
        .bar_addr(bar_addr), .bar_write_data(bar_write_data), .bar_read_data(bar_read_data),
        .credit_init(credit_init), .credit_return(credit_return), .credit_nh(credit_nh),
        .rx_valid(app_rx_valid && rx_completion), .rx_sop(app_rx_sop),
        .rx_eop(app_rx_eop), .rx_bad(app_rx_err), .rx_data(app_rx_data),
        .tx_ready(grant_ready && dma_granted),
        .tx_valid(dma_tx_valid), .tx_sop(dma_tx_sop), .tx_eop(dma_tx_eop),
        .tx_data(dma_tx_data), .tx_parity(dma_tx_parity)
    );
    end else begin : wide_dma_only
        assign {dma_tx_valid, dma_tx_sop, dma_tx_eop, dma_tx_data, dma_tx_parity} = '0;
    end endgenerate
endmodule


// A two-slot elastic queue. Each free slot samples the incoming bus
// independently of valid. Only the occupancy logic sees the handshake.
module tlp_beat_queue #(
    parameter integer WIDTH = 38,
    parameter integer NATIVE_READY = 0,
    parameter integer TX_QUEUE = 0
) (
    input  wire        clk, rst_n,
    input  wire        in_valid, out_ready,
    input  wire [WIDTH-1:0] in_beat,
    output wire        in_ready, in_ready_next, out_valid,
    output wire [WIDTH-1:0] out_beat
);
    reg [WIDTH-1:0] slot0, slot1;
    reg write_slot, read_slot;
    wire push = in_valid && in_ready;
    wire pop = out_valid && out_ready;
    assign out_beat = read_slot ? slot1 : slot0;

    generate if (NATIVE_READY) begin : ready_flags
        // Keep the hard block's late ready output out of the push logic
        // and update each occupancy flag in a single LUT.
        reg occupied, full;
        assign in_ready = !full;
        assign out_valid = occupied;
        assign in_ready_next = out_ready || (!full && !(occupied && push));
        if (TX_QUEUE) begin : tx_flags
            // Keep late PCIELL VC_TX_READY0 in the final LUT only.
            // A second beat already buffered also refills the head.
            (* syn_keep=1 *) wire refill;
            assign refill = in_valid || full;
            always @(posedge clk) begin
                if (!rst_n) occupied <= 1'b0;
                else occupied <= refill || (occupied && !out_ready);
            end
        end else begin : rx_flags
            always @(posedge clk)
                occupied <= rst_n && (in_valid || full || (occupied && !out_ready));
        end
        always @(posedge clk)
            full <= rst_n && !out_ready && (full || (occupied && in_valid));
    end else begin : beat_count
        reg [1:0] count;
        assign in_ready = !count[1];
        assign in_ready_next = pop || (!count[1] && (!count[0] || !push));
        assign out_valid = count != 0;
        always @(posedge clk) begin
            if (!rst_n) count <= 0;
            else case ({push, pop})
                2'b10: count <= count + 1'b1;
                2'b01: count <= count - 1'b1;
                default: ;
            endcase
        end
    end endgenerate

    always @(posedge clk) begin
        if (in_ready && !write_slot) slot0 <= in_beat;
        if (in_ready && write_slot) slot1 <= in_beat;
        if (!rst_n) begin
            write_slot <= 0;
            read_slot <= 0;
        end else begin
            if (push) write_slot <= !write_slot;
            if (pop) read_slot <= !read_slot;
        end
    end
endmodule
