// BAR0 boundary. No read latency or valid-cycle differences are permitted.
module compare (
    input wire clk, rst_n,
    input wire live, probe,
    input wire [223:0] status,
    input wire [9:0] probe_addr,
    output wire [31:0] read0,read1,
    input wire rx_valid,rx_sop,rx_eop,rx_bad,rx_bar0,
    input wire [1:0] rx_kind,
    input wire [31:0] rx_data,
    output wire rx_ready,
    input wire tx_ready,
    output wire tx_valid,tx_sop,tx_eop,
    output wire [31:0] tx_data,
    output wire [3:0] tx_parity,
    output wire cfg_valid,
    input wire cfg_ready,cfg_done,
    input wire [15:0] cfg_data,
    output wire bar_write,
    output wire [31:0] bar_write_data,
    output wire [9:0] address
);
    wire [9:0] addr0,addr1;
    wire [31:0] tx0,write0,dma_read0,dma_read1;
    wire rx0,v0,s0,e0,cfg0,we0;
    wire [3:0] parity0;
    assign address=addr1;
    probe_old p0(.clk,.bar_addr(probe?probe_addr:addr0),.status,.bar_read_data(read0));
    probe_new p1(.clk,.bar_addr(probe?probe_addr:addr1),.status,.bar_read_data(read1));

    dma_bar before_bar(.clk,.rst_n,.rx_valid,.rx_sop,.rx_eop,.rx_bad,.rx_bar0,.rx_kind,.rx_data,
        .rx_ready(rx0),.tx_ready,.tx_valid(v0),.tx_sop(s0),.tx_eop(e0),.tx_data(tx0),.tx_parity(parity0),
        .cfg_valid(cfg0),.cfg_ready,.cfg_done,.cfg_data,.bar_addr(addr0),.bar_read_data(live?read0:dma_read0),
        .bar_write(we0),.bar_write_data(write0));
    dma_bar after_bar(.clk,.rst_n,.rx_valid,.rx_sop,.rx_eop,.rx_bad,.rx_bar0,.rx_kind,.rx_data,
        .rx_ready,.tx_ready,.tx_valid,.tx_sop,.tx_eop,.tx_data,.tx_parity,
        .cfg_valid,.cfg_ready,.cfg_done,.cfg_data,.bar_addr(addr1),.bar_read_data(live?read1:dma_read1),
        .bar_write,.bar_write_data);

    wire [127:0] payload0,payload1;
    wire r0,r1,tv0,tv1,ts0,ts1,te0,te1;
    original old_dma(.clk,.codec_clk(clk),.rst_n,.credit_reset_n(rst_n),
        .bar_write(we0),.bar_addr(addr0),.bar_write_data(write0),.bar_read_data(dma_read0),
        .credit_init(1'b0),.credit_return(1'b0),.credit_nh(12'd0),
        .rx_valid(1'b0),.rx_sop(1'b0),.rx_eop(1'b0),.rx_bad(1'b0),.rx_data('0),
        .rx_ready(r0),.tx_ready(1'b0),.tx_valid(tv0),.tx_sop(ts0),.tx_eop(te0),.tx_data(payload0));
    dma_bench_wide new_dma(.clk,.codec_clk(clk),.rst_n,.credit_reset_n(rst_n),
        .bar_write,.bar_addr(addr1),.bar_write_data,.bar_read_data(dma_read1),
        .credit_init(1'b0),.credit_return(1'b0),.credit_nh(12'd0),
        .rx_valid(1'b0),.rx_sop(1'b0),.rx_eop(1'b0),.rx_bad(1'b0),.rx_data('0),
        .rx_ready(r1),.tx_ready(1'b0),.tx_valid(tv1),.tx_sop(ts1),.tx_eop(te1),.tx_data(payload1));

    always @(posedge clk) begin
        if ({addr0,rx0,v0,cfg0,we0,s0,e0,tx0,parity0,write0} !==
            {addr1,rx_ready,tx_valid,cfg_valid,bar_write,tx_sop,tx_eop,tx_data,tx_parity,bar_write_data})
            $fatal(1,"BAR response mismatch");
        if ({r0,tv0,ts0,te0,payload0} !== {r1,tv1,ts1,te1,payload1})
            $fatal(1,"DMA output mismatch");
        if ({old_dma.frame_id,old_dma.generation,old_dma.state,old_dma.errors,old_dma.reset_count} !==
            {new_dma.frame_id,new_dma.generation,new_dma.state,new_dma.errors,new_dma.reset_count})
            $fatal(1,"DMA control mismatch");
        if (rst_n && before_bar.state == 8 && {dma_read0,read0} !== {dma_read1,read1})
            $fatal(1,"Read data differs during SEND");
    end
endmodule
