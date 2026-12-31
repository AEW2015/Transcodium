// Typed Bank 2B adapter for the verified four-client ProRes output stage.
module p4v2_prores_av1_output_axi (
    input logic clk, memory_clk, rst, memory_ready, quiesce, allow_overlap, dual_packet,
    output logic quiesced, memory_idle, recovery_required,
    input logic cmd_valid,
    output logic cmd_ready, upload_window_ready,
    input logic [23:0] cmd_bytes, cmd_output_offset,
    input logic cmd_slot,
    input logic [31:0] cmd_lease,
    input logic preload_valid,
    output logic preload_ready,
    input logic [23:0] preload_bytes,
    input logic [31:0] preload_lease,
    input logic cancel_valid, cancel_slot,
    input logic [31:0] cancel_lease,
    input logic release_valid, release_slot,
    input logic [31:0] release_lease,
    output logic [1:0] output_leases, hd_leases,
    output logic decode_started, decode_slot, scale_started, scale_slot, read_started, read_slot,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic [16:0] done_bytes,
    output logic [23:0] done_output_offset,
    output logic done_slot,
    output logic [31:0] done_lease,
    output p4v2_bank2b_axi::request_t request,
    input p4v2_bank2b_axi::response_t response
);
    logic arvalid, arready, rready, rvalid, rlast;
    logic awvalid, awready, wvalid, wready, bready, bvalid;
    logic [32:0] araddr, awaddr;
    logic [7:0] arlen;
    logic [6:0] arid, awid, rid, bid;
    logic [1:0] rresp, bresp;
    logic [255:0] rdata, wdata;
    logic [31:0] wstrb;
    assign request.ar='{arvalid,araddr,arid,arlen,3'd5,2'd1,1'b0,4'd0,3'd0,14'd0};
    assign request.aw='{awvalid,awaddr,awid,8'd0,3'd5,2'd1,1'b0,4'd0,3'd0,14'd0};
    assign {request.rready,request.wvalid,request.wlast,request.bready,request.wdata,request.wstrb}=
           {rready,wvalid,1'b1,bready,wdata,wstrb};
    assign {arready,awready,wready,rvalid,rlast,bvalid,rresp,bresp,rid,bid,rdata}=response;
    prores_av1_output_stage backend (.*);
endmodule
