// clk is the 100 MHz codec clock. memory_clk is the 200 MHz EMIF user clock.
// rst is a coordinated whole-interface reset. flush affects only the codec session.
module uhd_ddr_transcode_dualclock (
    input logic clk, memory_clk, rst, flush, memory_ready,
    input logic s_valid, s_last, input logic [7:0] s_data, output logic s_ready,
    output logic byte_valid, byte_last, output logic [7:0] byte_data, input logic byte_ready,
    output logic done_valid, input logic done_ready, output logic [7:0] status,
    input logic [8:0] recon_sb, output logic [7:0] recon_y, recon_u, recon_v,
    output logic decoded_fire,scaled_fire, output logic [23:0] decoded_addr,
    output logic [63:0] decoded_pixels, output logic [15:0] scaled_pixel,
    output logic observed_ref_fire, observed_ref_wait, observed_write_wait,
    output logic [63:0] observed_ref_sample,
    output logic reference_valid, committed_bank, recovery_required, bus_idle,
    output logic [31:0] writes_accepted, reads_returned, writes_retired, commits,
    output logic arvalid, input logic arready, output logic [32:0] araddr,
    output logic [6:0] arid, output logic [7:0] arlen, output logic [2:0] arsize,
    output logic [1:0] arburst, output logic arlock, output logic [3:0] arqos,
    output logic [2:0] arprot, output logic [13:0] aruser,
    input logic rvalid, rlast, output logic rready, input logic [1:0] rresp,
    input logic [6:0] rid, input logic [255:0] rdata,
    output logic awvalid, input logic awready, output logic [32:0] awaddr,
    output logic [6:0] awid, output logic [7:0] awlen, output logic [2:0] awsize,
    output logic [1:0] awburst, output logic awlock, output logic [3:0] awqos,
    output logic [2:0] awprot, output logic [13:0] awuser,
    output logic wvalid, input logic wready, output logic [255:0] wdata,
    output logic [31:0] wstrb, output logic wlast, input logic bvalid,
    output logic bready, input logic [1:0] bresp, input logic [6:0] bid
);
    logic codec_rst, memory_rst, ready_codec, ready_memory_qualified;
    logic c_arvalid,c_arready,c_rvalid,c_rlast,c_rready,c_awvalid,c_awready,c_wvalid,c_wready,c_bvalid,c_bready;
    logic [32:0] c_araddr,c_awaddr;
    logic [7:0] c_arlen;
    logic [1:0] c_rresp,c_bresp;
    logic [6:0] c_rid,c_bid;
    logic [255:0] c_rdata,c_wdata;
    logic [31:0] c_wstrb;
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_codec(.clk,.reset_in(rst),.reset_out(codec_rst));
    altera_reset_synchronizer #(.DEPTH(2),.ASYNC_RESET(1)) rst_memory(.clk(memory_clk),.reset_in(rst),.reset_out(memory_rst));
    always_ff @(posedge memory_clk)
        ready_memory_qualified<=memory_ready && !memory_rst;
    altera_std_synchronizer_nocut #(.depth(3)) cal_sync (
        .clk,.reset_n(!codec_rst),.din(ready_memory_qualified),.dout(ready_codec));
    assign awlen=0;
    assign wlast=1;
    uhd_ddr_transcode codec_and_surfaces (
        .rst(codec_rst),.memory_ready(ready_codec),.four_beats(1'b0),.perf(),
        .arvalid(c_arvalid),.arready(c_arready),.araddr(c_araddr),.arlen(c_arlen),
        .rvalid(c_rvalid),.rlast(c_rlast),.rready(c_rready),.rresp(c_rresp),.rid(c_rid),.rdata(c_rdata),
        .awvalid(c_awvalid),.awready(c_awready),.awaddr(c_awaddr),.awlen(),
        .wvalid(c_wvalid),.wready(c_wready),.wdata(c_wdata),.wstrb(c_wstrb),.wlast(),
        .bvalid(c_bvalid),.bready(c_bready),.bresp(c_bresp),.bid(c_bid),.*
    );
    surface_axi_clock_bridge bridge (.codec_clk(clk),.*);
endmodule
