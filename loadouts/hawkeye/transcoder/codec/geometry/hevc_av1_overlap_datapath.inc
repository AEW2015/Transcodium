    import bank2b_axi::*;
    localparam logic [32:0] DONOR_APERTURE = 33'h102000000;
    localparam logic [32:0] DONOR_REFERENCE = 33'h100000000;
    localparam logic [32:0] REFERENCE0 = 33'h103001000;
    localparam logic [32:0] REFERENCE1 = 33'h104001000;
    logic clk_reset, mem_reset, core_reset;
    logic decoder_start, decoder_slot, decoder_ready, decoder_idle, decoder_done;
    logic decoder_recovery, committed_bank, reference_valid;
    logic [16:0] compressed_bytes;
    logic [7:0] decoder_status;
    logic encoder_start, encoder_slot, encoder_bank, encoder_ready, encoder_done, encoder_recovery;
    logic [7:0] encoder_status;
    logic [16:0] encoded_bytes;
    logic geom_input_complete;
    request_t decode_donor, decode, encode, memory;
    response_t decode_response, encode_response, memory_response;
    logic g_arvalid, g_rready, g_awvalid, g_wvalid, g_bready;
    logic [32:0] g_araddr, g_awaddr;
    logic [7:0] g_arlen;
    logic [255:0] g_wdata;
    logic [31:0] g_wstrb;
    logic c_arvalid, c_arready, c_rvalid, c_rlast, c_rready, c_awvalid, c_awready, c_wvalid, c_wready;
    logic c_bvalid, c_bready;
    logic [32:0] c_araddr, c_awaddr;
    logic [7:0] c_arlen;
    logic [1:0] c_rresp, c_bresp;
    logic [6:0] c_rid, c_bid;
    logic [255:0] c_rdata, c_wdata;
    logic [31:0] c_wstrb;

    altera_reset_synchronizer #(.DEPTH(2), .ASYNC_RESET(1)) reset_codec (
        .clk, .reset_in(core_reset), .reset_out(clk_reset)
    );
    altera_reset_synchronizer #(.DEPTH(2), .ASYNC_RESET(1)) reset_memory (
        .clk(memory_clk), .reset_in(core_reset), .reset_out(mem_reset)
    );

    hevc_av1_overlap_control #(.DDR_BASE(DDR_BASE)) control (.*);

    codec_ddr_packet_dualclock_owner_with_diag front (
        .clk, .memory_clk, .rst(core_reset), .flush(1'b0), .memory_ready,
        .command_valid(decoder_start), .command_ready(decoder_ready),
        .input_offset(decoder_slot ? 24'h010000 : 24'd0), .output_offset(24'hb40000),
        .input_bytes(compressed_bytes), .done_valid(decoder_done), .done_ready(1'b1),
        .done_status(decoder_status), .output_bytes(),
        .borrow_memory(), .memory_granted(), .scratch_owner(), .codec_flush(), .codec_quiet(), .scratch_quiet(),
        .reference_valid, .backend_quiesce(1'b0), .backend_idle(decoder_idle), .backend_quiesced(),
        .committed_bank, .recovery_required(decoder_recovery),
        .decoded_fire(), .observed_ref_fire(), .observed_ref_wait(), .observed_write_wait(),
        .decoded_pixels(), .observed_ref_sample(), .writes_accepted(), .reads_returned(), .writes_retired(), .commits(),
        .pio_flush(1'b0), .pio_s_valid(1'b0), .pio_s_last(1'b0), .pio_s_data(8'd0), .pio_s_ready(),
        .pio_byte_valid(), .pio_byte_last(), .pio_byte_data(), .pio_byte_ready(1'b0),
        .pio_done_valid(), .pio_done_status(), .pio_done_ready(1'b0), .stage_backend_idle(),
        .memory_request(decode_donor), .memory_response(decode_response)
    );

    surface_av1_1440 #(.SCALE_UHD(!NATIVE_UHD), .NATIVE_UHD(NATIVE_UHD),
                       .READ_WINDOW(READ_WINDOW), .PIXEL_BYTES(PIXEL_BYTES)) surface (
        .clk, .rst(clk_reset), .start_valid(encoder_start), .start_ready(encoder_ready),
        .surface_base(encoder_bank ? REFERENCE1 : REFERENCE0),
        .output_base(DONOR_APERTURE + (encoder_slot ? 33'hb50000 : 33'hb40000)),
        .done_valid(encoder_done), .done_ready(1'b1), .done_status(encoder_status), .done_bytes(encoded_bytes),
        .recovery_required(encoder_recovery), .input_complete(geom_input_complete),
        .arvalid(c_arvalid), .arready(c_arready), .araddr(c_araddr), .arlen(c_arlen),
        .rvalid(c_rvalid), .rready(c_rready), .rlast(c_rlast), .rresp(c_rresp), .rid(c_rid), .rdata(c_rdata),
        .awvalid(c_awvalid), .awready(c_awready), .awaddr(c_awaddr),
        .wvalid(c_wvalid), .wready(c_wready), .wdata(c_wdata), .wstrb(c_wstrb),
        .bvalid(c_bvalid), .bready(c_bready), .bresp(c_bresp), .bid(c_bid)
    );
    surface_axi_clock_bridge geometry_clock_crossing (
        .codec_clk(clk), .codec_rst(clk_reset), .memory_clk, .memory_rst(mem_reset),
        .c_arvalid, .c_arready, .c_araddr, .c_arlen, .c_rvalid, .c_rlast, .c_rready, .c_rresp, .c_rid, .c_rdata,
        .c_awvalid, .c_awready, .c_awaddr, .c_wvalid, .c_wready, .c_wdata, .c_wstrb, .c_bvalid, .c_bready, .c_bresp, .c_bid,
        .arvalid(g_arvalid), .arready(encode_response.arready), .araddr(g_araddr), .arlen(g_arlen),
        .rvalid(encode_response.rvalid), .rready(g_rready), .rlast(encode_response.rlast), .rresp(encode_response.rresp),
        .rid(encode_response.rid), .rdata(encode_response.rdata),
        .awvalid(g_awvalid), .awready(encode_response.awready), .awaddr(g_awaddr),
        .wvalid(g_wvalid), .wready(encode_response.wready), .wdata(g_wdata), .wstrb(g_wstrb),
        .bvalid(encode_response.bvalid), .bready(g_bready), .bresp(encode_response.bresp), .bid(encode_response.bid)
    );

    function automatic logic [32:0] local_address(input logic [32:0] address);
        return address >= DONOR_APERTURE ? address : REFERENCE0 + (address - DONOR_REFERENCE);
    endfunction

    always_comb begin
        decode = decode_donor;
        decode.ar.addr = local_address(decode_donor.ar.addr);
        decode.aw.addr = local_address(decode_donor.aw.addr);
        encode = '0;
        encode.ar.valid = g_arvalid;
        encode.ar.addr = g_araddr;
        encode.ar.id = 2;
        encode.ar.len = g_arlen;
        encode.aw.valid = g_awvalid;
        encode.aw.addr = g_awaddr;
        encode.aw.id = 3;
        encode.rready = g_rready;
        encode.wvalid = g_wvalid;
        encode.wlast = 1;
        encode.wdata = g_wdata;
        encode.wstrb = g_wstrb;
        encode.bready = g_bready;
    end

    geometry_axi_arbiter arbiter (.clk(memory_clk), .rst(mem_reset), .decode, .encode,
                                 .decode_response, .encode_response, .memory, .memory_response);
    assign memory_response = {arready, awready, wready, rvalid, rlast, bvalid, rresp, bresp, rid, bid, rdata};
    assign {arvalid, arlen, arid} = {memory.ar.valid, memory.ar.len, memory.ar.id};
    assign {awvalid, awid, wvalid, wdata, wstrb} = {memory.aw.valid, memory.aw.id, memory.wvalid, memory.wdata, memory.wstrb};
    assign araddr = DDR_BASE + ({31'd0, memory.ar.addr} - {31'd0, DONOR_APERTURE});
    assign awaddr = DDR_BASE + ({31'd0, memory.aw.addr} - {31'd0, DONOR_APERTURE});
    assign {rready, bready} = {memory.rready, memory.bready};
endmodule
