// Five independent ready/valid channels for sequential single-beat writes and read bursts.
// Only coordinated interconnect resets enter the crossing. A session flush is
// handled by the master's normal drain logic and is never an AXI reset.
module p4v2_surface_axi_clock_bridge (
    input logic codec_clk, codec_rst, memory_clk, memory_rst,
    input logic c_arvalid, output logic c_arready, input logic [32:0] c_araddr,
    input logic [7:0] c_arlen,
    output logic c_rvalid, c_rlast, input logic c_rready, output logic [1:0] c_rresp,
    output logic [6:0] c_rid, output logic [255:0] c_rdata,
    input logic c_awvalid, output logic c_awready, input logic [32:0] c_awaddr,
    input logic c_wvalid, output logic c_wready, input logic [255:0] c_wdata, input logic [31:0] c_wstrb,
    output logic c_bvalid, input logic c_bready, output logic [1:0] c_bresp, output logic [6:0] c_bid,
    output logic arvalid, input logic arready, output logic [32:0] araddr,
    output logic [7:0] arlen,
    input logic rvalid, rlast, output logic rready, input logic [1:0] rresp,
    input logic [6:0] rid, input logic [255:0] rdata,
    output logic awvalid, input logic awready, output logic [32:0] awaddr,
    output logic wvalid, input logic wready, output logic [255:0] wdata, output logic [31:0] wstrb,
    input logic bvalid, output logic bready, input logic [1:0] bresp, input logic [6:0] bid
);
    p4v2_surface_axi_channel #(.WIDTH(41), .DEPTH(4)) ar (.s_clk(codec_clk),.s_rst(codec_rst),.s_valid(c_arvalid),.s_ready(c_arready),.s_data({c_arlen,c_araddr}),
        .m_clk(memory_clk),.m_rst(memory_rst),.m_valid(arvalid),.m_ready(arready),.m_data({arlen,araddr}));
    p4v2_surface_axi_channel #(.WIDTH(33), .DEPTH(4)) aw (.s_clk(codec_clk),.s_rst(codec_rst),.s_valid(c_awvalid),.s_ready(c_awready),.s_data(c_awaddr),
        .m_clk(memory_clk),.m_rst(memory_rst),.m_valid(awvalid),.m_ready(awready),.m_data(awaddr));
    p4v2_surface_axi_channel #(.WIDTH(288), .DEPTH(8)) w (.s_clk(codec_clk),.s_rst(codec_rst),.s_valid(c_wvalid),.s_ready(c_wready),.s_data({c_wstrb,c_wdata}),
        .m_clk(memory_clk),.m_rst(memory_rst),.m_valid(wvalid),.m_ready(wready),.m_data({wstrb,wdata}));
    p4v2_surface_axi_channel #(.WIDTH(266), .DEPTH(8), .PREDECODE_WRITE_GRAY(1'b1)) r (.s_clk(memory_clk),.s_rst(memory_rst),.s_valid(rvalid),.s_ready(rready),.s_data({rid,rresp,rlast,rdata}),
        .m_clk(codec_clk),.m_rst(codec_rst),.m_valid(c_rvalid),.m_ready(c_rready),.m_data({c_rid,c_rresp,c_rlast,c_rdata}));
    // Register B after the CDC RAM, before the writer's fault/abort fanout.
    // Count an outstanding write until the codec consumes its response.
    // Hold on stall and allow dequeue and replacement on the same edge.
    logic b_valid, b_take;
    logic [8:0] b_payload;
    assign b_take = !c_bvalid || c_bready;
    always_ff @(posedge codec_clk or posedge codec_rst) begin
        if (codec_rst)
            c_bvalid <= 1'b0;
        else if (b_take)
            c_bvalid <= b_valid;
    end
    always_ff @(posedge codec_clk)
        if (b_take && b_valid)
            {c_bid,c_bresp} <= b_payload;

    // The 32-entry store keeps this narrow response CDC in dual-clock RAM.
    p4v2_surface_axi_channel #(.WIDTH(9), .DEPTH(32), .PREDECODE_WRITE_GRAY(1'b1)) b (.s_clk(memory_clk),.s_rst(memory_rst),.s_valid(bvalid),.s_ready(bready),.s_data({bid,bresp}),
        .m_clk(codec_clk),.m_rst(codec_rst),.m_valid(b_valid),.m_ready(b_take),.m_data(b_payload));
endmodule

module p4v2_surface_axi_channel #(
    parameter int WIDTH=1,
    parameter int DEPTH=4,
    parameter bit PREDECODE_WRITE_GRAY=1'b0
) (
    input logic s_clk, s_rst, s_valid,
    output logic s_ready,
    input logic [WIDTH-1:0] s_data,
    input logic m_clk, m_rst, m_ready,
    output logic m_valid,
    output logic [WIDTH-1:0] m_data
);
    // Only the coordinated interface reset clears the FIFO. Session flush
    // leaves staged beats owned by the current AXI transfer until drained.
    p4v2_native_stream_async_fifo #(.WIDTH(WIDTH), .DEPTH(DEPTH),
                                  .PREDECODE_WRITE_GRAY(PREDECODE_WRITE_GRAY)) queue (
        .w_clk(s_clk), .w_reset_n(!s_rst), .w_valid(s_valid), .w_ready(s_ready), .w_data(s_data),
        .w_credits(), .w_all_returned(), .r_clk(m_clk), .r_reset_n(!m_rst),
        .r_valid(m_valid), .r_ready(m_ready), .r_data(m_data), .r_available()
    );
endmodule
