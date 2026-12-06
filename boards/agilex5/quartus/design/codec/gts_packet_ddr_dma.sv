// DMA-only native GTS endpoint data plane. RX receives PF0 completions only.
// BAR command delivery and shared TX arbitration are external.
module gts_packet_ddr_dma (
    input logic host_clk, memory_clk, flush_async, memory_reset,
    input logic permitted, memory_ready, pcie_reset,
    output logic host_active, memory_active, memory_idle, recovery_required,
    input logic [31:0] session_id,
    input logic cmd_valid, cmd_to_host, cmd_eos,
    output logic cmd_ready,
    input logic [31:0] cmd_session, cmd_sequence, cmd_length, host_capacity, ddr_capacity,
    input logic [63:0] cmd_pts, cmd_host_addr,
    input logic [32:0] cmd_ddr_addr,
    output logic done_valid, done_to_host, done_eos,
    input logic done_ready,
    output logic [2:0] done_status,
    output logic [31:0] done_session, done_sequence, done_length,
    output logic [63:0] done_pts,

    input logic [15:0] requester_id, input logic credit_valid, input logic [18:0] credit_data,
    output logic requester_idle, quarantine_fault,
    output logic tx_valid, tx_last, input logic tx_ready,
    output logic [127:0] tx_data, output logic [15:0] tx_keep,
    input logic rx_valid, rx_last, output logic rx_ready,
    input logic [127:0] rx_data, input logic [15:0] rx_keep,
    output logic arlock, awlock, output logic [3:0] arqos, awqos,
    output logic [2:0] arprot, awprot, output logic [13:0] aruser, awuser,
    output logic arvalid, input logic arready, output logic [32:0] araddr,
    output logic [6:0] arid, output logic [7:0] arlen, output logic [2:0] arsize,
    output logic [1:0] arburst, input logic rvalid, output logic rready,
    input logic [6:0] rid, input logic rlast, input logic [1:0] rresp,
    input logic [255:0] rdata,
    output logic awvalid, input logic awready, output logic [32:0] awaddr,
    output logic [6:0] awid, output logic [7:0] awlen, output logic [2:0] awsize,
    output logic [1:0] awburst, output logic wvalid, input logic wready,
    output logic [255:0] wdata, output logic [31:0] wstrb, output logic wlast,
    input logic bvalid, output logic bready, input logic [6:0] bid, input logic [1:0] bresp
);
    logic host_rd_valid, host_rd_ready, host_rsp_valid, host_rsp_ready, host_rsp_error;
    logic host_wr_valid, host_wr_ready, fence_valid, fence_ack, fence_error;
    logic [4:0] host_bytes;
    logic [63:0] host_addr;
    logic [127:0] host_rsp_data, host_wr_data;
    logic [15:0] host_wr_keep;
    logic posted_credit, nonposted_credit, take_posted, take_nonposted;
    wire requester_ready=permitted && !quarantine_fault;
    assign arlock=0; assign awlock=0; assign arqos=0; assign awqos=0;
    assign arprot=0; assign awprot=0; assign aruser=0; assign awuser=0;

    packet_ddr_dma dma (.flush_async(flush_async || pcie_reset),.*);
    gts_ddr_requester requester (.clk(host_clk),.rst(pcie_reset),.client_active(host_active),.*);
    gts_tx_credits credits (
        .clk(host_clk),.rst(pcie_reset),.update_valid(credit_valid),.update_data(credit_data),
        .take(take_posted || take_nonposted),.kind(take_posted ? 2'd0 : 2'd1),
        .data_units(take_posted ? 7'd1 : 7'd0),.write_ok(posted_credit),
        .read_ok(nonposted_credit),.completion_ok(),.write_units(7'd1)
    );
endmodule
