"""Clock the x32 DDR controller's local AXI and APB sides from CLKOS2."""
CLOCK_NOTE="""    // PCIe LMMI already owns the only oscillator. The 83 1/3 MHz
    // application CLKOS2 also clocks the controller's asynchronous AXI
    // input and APB training logic. The PHY keeps its own AB19 PLL.
    wire axi_clk;
"""
SEQUENCER="""    // IPUG-02127-2.2 Table 4.1 requires 5 APB clocks after rst_n_i
    // before the first register access. The first two stages capture
    // release, then hold the APB sequencer a further six full cycles.
    wire ddr_reset_n = axi_rst_pipe[3];
    wire sclk_reset_n = sclk_rst_pipe[3];
    wire sequencer_release_n = ddr_reset_n && sclk_reset_n;
    (* async_reg="true", syn_preserve=1 *) logic [7:0] seq_release;
    always_ff @(posedge axi_clk or negedge sequencer_release_n)
        if (!sequencer_release_n) seq_release <= 0;
        else seq_release <= {seq_release[6:0],1'b1};
    wire seq_reset_n = seq_release[7];

"""


def adapt(board,bridge,pdc,sources,sub):
    for x in ('pll_aclk_pclk.sv','lscc_osc.sv','osc0.sv'):
        del sources[x]
    board=sub(board,'    wire osc_clk_90, apb_clk_90, axi_clk, user_pll_lock;\n',CLOCK_NOTE)
    board=board[:board.index('    wire user_clocks_ready')] + board[board.index('    (* async_reg='):]
    board=sub(board,'axi_rst_pipe, apb_rst_pipe, sclk_rst_pipe','axi_rst_pipe, sclk_rst_pipe')
    board=board[:board.index('    always_ff @(posedge apb_clk_90')] + board[board.index('    always_ff @(posedge controller_sclk'):]
    board=board[:board.index('    wire ddr_reset_n =')] + SEQUENCER +board[board.index('    wire apb_penable,'):]
    board=board.replace('user_clocks_ready','board_reset_n').replace('apb_clk_90','axi_clk')
    board=sub(board,'.reset_n_i(apb_reset_n)', '.reset_n_i(seq_reset_n)')
    board=board.replace('apb_reset_n','ddr_reset_n')
    # clk_codec clocks both the downstream codec and the AXI FIFOs. Leave
    # the existing internal net name stable for the generated-clock PDC.
    bridge=sub(bridge,'    input wire axi_clk, ddr_reset_n, ddr_trained,',
               '    output wire axi_clk,\n    input wire ddr_reset_n, ddr_trained,')
    bridge=sub(bridge,'    assign ddr_app_reset_n = app_reset_n;',
               '    assign ddr_app_reset_n = app_reset_n && pll_locked;\n    assign axi_clk = clk_codec;')
    pdc=pdc[:pdc.index('# Lesson 10 AXI clock')] + pdc[pdc.index('# Start scoped LPDDR4 IP'):]
    pdc=pdc[:pdc.index('# Asynchronous FIFO data,')]
    pdc+='# APB and AXI share codec_clk. Existing DMA/codec CDC limits include ddr_stats.\n'
    return board,bridge,pdc
