module prores_concurrent_h2d_test_top (
    input logic pld_clk, gts_credit_valid, gts_tx_ready, gts_rx_valid, gts_rx_last,
    input logic [18:0] gts_credit_data,
    input logic [127:0] gts_rx_data,
    input logic [15:0] gts_rx_keep,
    output logic gts_tx_valid, gts_tx_last, gts_rx_ready,
    output logic [127:0] gts_tx_data,
    output logic [15:0] gts_tx_keep,
    output logic [15:0] debug_state,
    input logic clk, memory_clk, rst, memory_ready, quiesce, allow_overlap, dual_packet,
    output logic quiesced, memory_idle, recovery_required,
    input logic cmd_valid,
    output logic cmd_ready,
    input logic [23:0] cmd_bytes, cmd_output_offset,
    input logic cmd_slot,
    input logic [31:0] cmd_lease,
    input logic h2d_submit_valid,
    output logic h2d_submit_ready, h2d_recovery_required,
    output logic h2d_done_valid, h2d_done_slot,
    output logic [23:0] h2d_done_bytes,
    output logic [31:0] h2d_done_lease,
    output logic [7:0] h2d_done_status,
    input logic h2d_done_ready,
    input logic h2d_data_valid, h2d_data_last,
    input logic [255:0] h2d_data,
    input logic [31:0] h2d_data_strb,
    output logic h2d_data_ready,
    output logic seal_valid, preload_ready,
    input logic cancel_valid, cancel_slot,
    input logic [31:0] cancel_lease,
    output logic [1:0] output_leases, hd_leases,
    output logic decode_started, decode_slot, scale_started, scale_slot, read_started, read_slot,
    output logic done_valid,
    input logic done_ready,
    output logic [7:0] done_status,
    output logic [16:0] done_bytes,
    output logic [23:0] done_output_offset,
    output logic done_slot,
    output logic [31:0] done_lease,
    input logic d2h_submit_valid, d2h_submit_slot,
    input logic [31:0] d2h_submit_lease,
    output logic d2h_submit_ready, d2h_recovery_required,
    output logic d2h_done_valid, d2h_done_slot,
    output logic [31:0] d2h_done_lease,
    output logic [16:0] d2h_done_bytes,
    output logic [7:0] d2h_done_status,
    input logic d2h_done_ready,
    output logic d2h_data_valid, d2h_data_last,
    output logic [5:0] d2h_data_count,
    output logic [255:0] d2h_data,
    output logic d2h_data_ready,
    input logic [16:0] d2h_request_bytes,
    input logic [63:0] d2h_host_addr,
    input logic [31:0] d2h_host_capacity,
    output logic d2h_join_valid,
    output logic [7:0] d2h_join_status,
    output logic gts_take_posted, gts_take_nonposted, gts_unexpected, gts_fence_ack,
    output logic awvalid, wvalid, wlast, bready,
    input logic awready, wready, bvalid,
    output logic [32:0] awaddr,
    output logic [6:0] awid,
    output logic [255:0] wdata,
    output logic [31:0] wstrb,
    input logic [1:0] bresp,
    input logic [6:0] bid,
    output logic arvalid, rready,
    input logic arready, rvalid, rlast,
    output logic [32:0] araddr,
    output logic [7:0] arlen,
    output logic [6:0] arid,
    input logic [1:0] rresp,
    input logic [6:0] rid,
    input logic [255:0] rdata
);
    bank2b_axi::request_t codec_request,read_request,write_request,read_port,write_port;
    bank2b_axi::response_t codec_response,read_result,write_result,physical_read,physical_write;
    logic backend_ready,upload_window_ready,release_valid,release_slot;
    logic [31:0] release_lease;
    logic admit;
    logic [23:0] seal_bytes;
    logic [31:0] seal_lease;
    // Each arbitrator receives only the bus channels it owns.
    assign read_request={codec_request.ar,bank2b_axi::address_t'('0),codec_request.rready,291'd0};
    assign write_request={bank2b_axi::address_t'('0),codec_request.aw,1'b0,codec_request.wvalid,
                          codec_request.wlast,codec_request.bready,codec_request.wdata,codec_request.wstrb};
    assign codec_response={read_result.arready,write_result.awready,write_result.wready,read_result.rvalid,
                           read_result.rlast,write_result.bvalid,read_result.rresp,write_result.bresp,
                           read_result.rid,write_result.bid,read_result.rdata};
    assign physical_read={arready,2'b0,rvalid,rlast,1'b0,rresp,2'b0,rid,7'd0,rdata};
    assign physical_write={1'b0,awready,wready,2'b0,bvalid,2'b0,bresp,7'd0,bid,256'd0};
    assign {arvalid,araddr,arid,arlen,rready}={read_port.ar.valid,read_port.ar.addr,read_port.ar.id,
                                             read_port.ar.len,read_port.rready};
    assign {awvalid,awaddr,awid,wvalid,wlast,bready,wdata,wstrb}={write_port.aw.valid,write_port.aw.addr,
            write_port.aw.id,write_port.wvalid,write_port.wlast,write_port.bready,write_port.wdata,write_port.wstrb};

    prores_av1_output_axi backend (
        .cmd_valid(admit),.cmd_ready(backend_ready),
        .preload_valid(seal_valid),.preload_bytes(seal_bytes),.preload_lease(seal_lease),
        .request(codec_request),.response(codec_response),.*
    );
    logic upload_tx_valid, upload_tx_last, upload_tx_ready, upload_rx_valid, upload_rx_ready;
    logic output_tx_valid, output_tx_last, output_tx_ready, output_rx_valid, output_rx_ready;
    logic [127:0] upload_tx_data, output_tx_data;
    logic [15:0] upload_tx_keep, output_tx_keep;
    logic reader_submit, reader_ready, reader_accept, reader_recovery, bridge_recovery, pld_permitted;
    assign d2h_recovery_required=reader_recovery || bridge_recovery;
    packet_cdc_sync memory_available (.clk(pld_clk),.rst,.async_bit(memory_ready),.synced_bit(pld_permitted));

    gts_share shared_link (
        .clk(pld_clk),.reset(rst),.credit_valid(gts_credit_valid),.credit_data(gts_credit_data),
        .tx_valid(gts_tx_valid),.tx_last(gts_tx_last),.tx_ready(gts_tx_ready),.tx_data(gts_tx_data),.tx_keep(gts_tx_keep),
        .take_posted(gts_take_posted),.take_nonposted(gts_take_nonposted),
        .rx_valid(gts_rx_valid),.rx_last(gts_rx_last),.rx_ready(gts_rx_ready),.rx_data(gts_rx_data),
        .unexpected_completion(gts_unexpected),.waiting_read_credit(),.waiting_write_credit(),.idle(),.*
    );
    concurrent_native_d2h output_bridge (
        .codec_clk(clk),.memory_clk,.pld_clk,.reset(rst),
        .submit_valid(d2h_submit_valid),.submit_slot(d2h_submit_slot),.submit_lease(d2h_submit_lease),
        .submit_bytes(d2h_request_bytes),.submit_host_addr(d2h_host_addr),.submit_host_capacity(d2h_host_capacity),
        .submit_ready(d2h_submit_ready),.recovery_required(bridge_recovery),
        .result_ready(d2h_done_ready),.result_valid(d2h_join_valid),.result_status(d2h_join_status),
        .reader_submit,.reader_submit_ready(reader_ready),.reader_done(d2h_done_valid),.reader_done_slot(d2h_done_slot),
        .reader_done_lease(d2h_done_lease),.reader_done_bytes(d2h_done_bytes),.reader_done_status(d2h_done_status),
        .reader_accept,.reader_data_valid(d2h_data_valid),.reader_data_last(d2h_data_last),
        .reader_data_count(d2h_data_count),.reader_data(d2h_data),.reader_data_ready(d2h_data_ready),
        .permitted(pld_permitted),.requester_id(16'h0100),.posted_credit(1'b1),.nonposted_credit(1'b1),
        .take_posted(),.take_nonposted(),.requester_idle(),.requester_quarantine(),.native_fence_ack(gts_fence_ack),
        .tx_valid(output_tx_valid),.tx_last(output_tx_last),.tx_ready(output_tx_ready),
        .tx_data(output_tx_data),.tx_keep(output_tx_keep),.rx_valid(output_rx_valid),.rx_ready(output_rx_ready),
        .rx_last(gts_rx_last),.rx_data(gts_rx_data),.rx_keep(gts_rx_keep)
    );

    prores_concurrent_d2h consumer (
        .commit_valid(done_valid && done_ready && done_status==0),.commit_slot(done_slot),
        .commit_lease(done_lease),.commit_offset(done_output_offset),.commit_bytes(done_bytes),
        .d2h_submit_valid(reader_submit),.d2h_submit_ready(reader_ready),.d2h_done_ready(reader_accept),
        .d2h_recovery_required(reader_recovery),.codec_request(read_request),.codec_response(read_result),
        .memory_request(read_port),.memory_response(physical_read),.*
    );
    prores_concurrent_h2d producer (
        .gts_credit_valid(1'b1),.gts_credit_data(19'h10000),
        .gts_tx_valid(upload_tx_valid),.gts_tx_last(upload_tx_last),.gts_tx_ready(upload_tx_ready),
        .gts_tx_data(upload_tx_data),.gts_tx_keep(upload_tx_keep),
        .gts_rx_valid(upload_rx_valid),.gts_rx_ready(upload_rx_ready),
        .backend_recovery(recovery_required),.shared_request(write_request),.shared_response(write_result),
        .memory_request(write_port),.memory_response(physical_write),.*
    );
endmodule
