// Joined requester and adapter. Report a terminal to the host only when
// all accepted DDR writes have drained, including after a requester fault.
module p4v2_gts_aligned_h2d_axi #(
    parameter logic [6:0] AXI_ID = 7'd0,
    parameter int MAX_PENDING_B = 8
) (
    input  logic clk, memory_clk, rst, host_abort, permitted,
    input  logic [15:0] requester_id,
    input  logic credit_valid,
    input  logic [18:0] credit_data,

    input  logic command_valid,
    output logic command_ready,
    input  logic [63:0] command_host_address,
    input  logic [31:0] command_host_capacity,
    input  logic [23:0] command_ddr_offset,
    input  logic [24:0] command_bytes,
    output logic done_valid, done_error, quarantined,
    input  logic done_ready,

    output logic tx_valid, tx_last,
    input  logic tx_ready,
    output logic [127:0] tx_data,
    output logic [15:0] tx_keep,
    input  logic rx_valid, rx_last,
    output logic rx_ready,
    input  logic [127:0] rx_data,
    input  logic [15:0] rx_keep,

    output logic session_reset, idle, faulted,
    output logic store_valid, store_ready, store_retired, store_error,
    output logic [32:0] store_address,
    output logic [255:0] store_data,
    output logic awvalid,
    input  logic awready,
    output logic [32:0] awaddr,
    output logic [6:0] awid,
    output logic [7:0] awlen,
    output logic [2:0] awsize,
    output logic [1:0] awburst,
    output logic wvalid,
    input  logic wready,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    output logic wlast,
    input  logic bvalid,
    output logic bready,
    input  logic [6:0] bid,
    input  logic [1:0] bresp
);
    logic requester_done, requester_done_ready;
    assign done_valid=requester_done && idle && !session_reset;
    assign requester_done_ready=done_ready && idle && !session_reset;
    p4v2_gts_aligned_h2d requester (.rst(session_reset),.done_valid(requester_done),
                              .done_ready(requester_done_ready),.*);
    p4v2_h2d_axi_write #(.AXI_ID(AXI_ID), .MAX_PENDING_B(MAX_PENDING_B)) writes (.*);
endmodule
