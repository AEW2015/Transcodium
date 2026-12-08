`timescale 1ns/1ps
module hawkeye_dma_bank_arbiter_tb #(
    parameter bit DEFER_FULL_WRITE = 0
);
    import hawkeye_mem_pkg::*;
    logic clk = 0, reset_n = 0;
    always #10 clk = !clk;

    mem_request_t base_request = '0, upload_request = '0, download_request = '0;
    mem_response_t memory_response = '0;
    wire mem_request_t memory_request;
    wire mem_response_t base_response, upload_response, download_response;
    logic idle, protocol_fault;

    hawkeye_dma_bank_arbiter #(.READ_DEPTH(3), .WRITE_DEPTH(2)) arbiter (.*);

    // Drive requests on falling edges and keep every presented valid and
    // payload until the corresponding independent ready handshakes.
    task automatic step;
        @(posedge clk);
        @(negedge clk);
    endtask

    task automatic bounce_reset;
        reset_n = 0;
        base_request = '0;
        upload_request = '0;
        download_request = '0;
        memory_response = '0;
        step();
        reset_n = 1;
        #1;
        if (!idle || protocol_fault) $fatal(1, "arbiter did not reset cleanly");
    endtask

    task automatic read_offer(input bit native_client, input logic [63:0] address,
                              input logic [7:0] len, input logic [6:0] id);
        if (native_client) begin
            download_request.arvalid = 1;
            download_request.araddr = address;
            download_request.arlen = len;
            download_request.arid = id;
        end else begin
            base_request.arvalid = 1;
            base_request.araddr = address;
            base_request.arlen = len;
            base_request.arid = id;
        end
    endtask

    task automatic check_read_offer(input bit native_client, input logic [63:0] address,
                                    input logic [7:0] len, input bit ready);
        #1;
        if (!memory_request.arvalid || memory_request.araddr != address || memory_request.arlen != len ||
            memory_request.arid != {6'd0, native_client} || base_response.arready != (!native_client && ready) ||
            download_response.arready != (native_client && ready) || upload_response.arready)
            $fatal(1, "AR owner, address, length or translated ID mismatch");
    endtask

    task automatic base_write_pair(input logic [63:0] address, input logic [6:0] id, input logic [255:0] data);
        base_request.awvalid = 1;
        base_request.awaddr = address;
        base_request.awid = id;
        base_request.wvalid = 1;
        base_request.wdata = data;
        base_request.wstrb = 32'hfe12_3456;
    endtask

    task automatic check_base_write_pair(input logic [63:0] address, input logic [255:0] data);
        #1;
        if (!memory_request.awvalid || !memory_request.wvalid || memory_request.awid != 0 ||
            memory_request.awaddr != address || memory_request.wdata != data ||
            memory_request.wstrb != 32'hfe12_3456 || !base_response.awready || !base_response.wready ||
            upload_response.awready || upload_response.wready)
            $fatal(1, "independent codec write did not preserve both channels");
    endtask

    task automatic write_return(input bit native_client, input logic [6:0] original_id,
                                input logic [1:0] code, input bit ready);
        memory_response.bvalid = 1;
        memory_response.bid = {6'd0, native_client};
        memory_response.bresp = code;
        #1;
        if (memory_request.bready != ready || base_response.bvalid != !native_client ||
            upload_response.bvalid != native_client || download_response.bvalid)
            $fatal(1, "B response was delivered to the wrong client or ignored backpressure");
        if (native_client ? (upload_response.bid != original_id || upload_response.bresp != code) :
                            (base_response.bid != original_id || base_response.bresp != code))
            $fatal(1, "B lost original ID or error status");
    endtask

    task automatic read_return(input bit native_client, input logic [6:0] original_id, input bit last,
                               input logic [1:0] code, input logic [255:0] data, input bit ready);
        memory_response.rvalid = 1;
        memory_response.rid = {6'd0, native_client};
        memory_response.rlast = last;
        memory_response.rresp = code;
        memory_response.rdata = data;
        #1;
        if (memory_request.rready != ready || base_response.rvalid != !native_client ||
            download_response.rvalid != native_client || upload_response.rvalid)
            $fatal(1, "R response was delivered to the wrong client or ignored backpressure");
        if (native_client ?
            (download_response.rid != original_id || download_response.rlast != last ||
             download_response.rresp != code || download_response.rdata != data) :
            (base_response.rid != original_id || base_response.rlast != last ||
             base_response.rresp != code || base_response.rdata != data))
            $fatal(1, "R lost original ID, RLAST, error status or payload");
    endtask

    initial begin
        repeat (3) @(negedge clk);
        bounce_reset();
        memory_response.awready = 1;
        read_offer(0, 64'h00b40000, 2, 7'h7d);
        base_request.awvalid = 1;
        base_request.awaddr = 64'h00b40300;
        base_request.awid = 7'h7e;
        check_read_offer(0, 64'h00b40000, 2, 0);
        if (!base_response.awready || memory_request.awaddr != 64'h00b40300 ||
            memory_request.awid != 0 || memory_request.wvalid)
            $fatal(1, "AW-first codec request was not accepted independently");
        step();
        base_request.awvalid = 0;
        read_offer(1, 64'h00f40000, 0, 7'h7d);
        upload_request.wvalid = 1;
        upload_request.wdata = 256'hfedcba98;
        upload_request.wstrb = 32'h07ff_ffff;
        memory_response.wready = 1;
        check_read_offer(0, 64'h00b40000, 2, 0);
        if (memory_request.wvalid || upload_response.wready)
            $fatal(1, "H2C stole the data channel of a split codec write");
        step();
        memory_response.arready = 1;
        check_read_offer(0, 64'h00b40000, 2, 1);
        step();
        base_request.arvalid = 0;
        base_request.wvalid = 1;
        base_request.wdata = 256'h04030201;
        base_request.wstrb = 32'hffff_ffff;
        check_read_offer(1, 64'h00f40000, 0, 1);
        if (!base_response.wready || upload_response.wready || memory_request.awvalid ||
            memory_request.wdata != 256'h04030201 || memory_request.wstrb != 32'hffff_ffff)
            $fatal(1, "codec write lost its saved AW owner");
        step();
        download_request.arvalid = 0;
        base_request.wvalid = 0;
        base_write_pair(64'h00801000, 7'h65, 256'h111103);
        #1;
        if (memory_request.awvalid || !upload_response.wready || base_response.wready ||
            memory_request.wdata != 256'hfedcba98 || memory_request.wstrb != 32'h07ff_ffff)
            $fatal(1, "round-robin DMA W-first acceptance did not proceed");
        step();
        upload_request.wvalid = 0;
        upload_request.awvalid = 1;
        upload_request.awaddr = 64'h00400000;
        upload_request.awid = 7'h7e;
        memory_response.awready = 0;
        #1;
        if (!memory_request.awvalid || memory_request.awid != 1 || memory_request.awaddr != 64'h00400000 ||
            memory_request.wvalid || base_response.awready || base_response.wready)
            $fatal(1, "AW owner changed while the H2C data half was pending");
        step();
        memory_response.awready = 1;
        #1;
        if (!upload_response.awready || base_response.awready) $fatal(1, "DMA AW was not paired with its W");
        step();
        upload_request.awvalid = 0;
        check_base_write_pair(64'h00801000, 256'h111103);
        read_offer(0, 64'h00806000, 0, 7'h7f);
        check_read_offer(0, 64'h00806000, 0, 1);
        step();
        base_request.awvalid = 0;
        base_request.wvalid = 0;
        read_offer(0, 64'h00807000, 0, 7'h7e);
        check_read_offer(0, 64'h00807000, 0, 1);
        step();
        read_offer(0, 64'h00808000, 0, 7'h61);
        base_write_pair(64'h00801200, 7'h05, 256'h4444);
        #1;
        if (memory_request.arvalid || memory_request.awvalid || memory_request.wvalid || idle)
            $fatal(1, "arbiter admitted a command without owner credits");

        // Return DMA B ahead of the older codec B. A stalled codec R beat
        // cannot redirect the B response, nor can a B stall retire R.
        base_request.bready = 1;
        upload_request.bready = 0;
        base_request.rready = 0;
        download_request.rready = 1;
        write_return(1, 7'h7e, 2, 0);
        read_return(0, 7'h7d, 0, 0, 256'hace001, 0);
        step();
        write_return(1, 7'h7e, 2, 0);
        read_return(0, 7'h7d, 0, 0, 256'hace001, 0);
        upload_request.bready = 1;
        base_request.rready = 1;
        write_return(1, 7'h7e, 2, 1);
        read_return(0, 7'h7d, 0, 0, 256'hace001, 1);
        step();
        memory_response.bvalid = 0;
        // DMA RLAST interleaves before the codec burst ends. The codec's
        // oldest original ID and credit must survive its non-last beats.
        download_request.rready = 0;
        read_return(1, 7'h7d, 1, 3, 256'h9999, 0);
        step();
        download_request.rready = 1;
        read_return(1, 7'h7d, 1, 3, 256'h9999, 1);
        step();
        read_return(0, 7'h7d, 0, 2, 256'hace002, 1);
        if (memory_request.arvalid) $fatal(1, "non-last response freed a read request");
        step();

        // Exercise both full FIFOs. The retimed write path returns credit
        // after the edge that retires B while read replacement stays immediate.
        write_return(0, 7'h7e, 3, 1);
        read_return(0, 7'h7d, 1, 0, 256'hace003, 1);
        if (DEFER_FULL_WRITE) begin
            if (memory_request.awvalid || memory_request.wvalid || base_response.awready || base_response.wready)
                $fatal(1, "full write queue admitted a pair on its B retirement edge");
        end else check_base_write_pair(64'h00801200, 256'h4444);
        check_read_offer(0, 64'h00808000, 0, 1);
        step();
        base_request.arvalid = 0;
        if (DEFER_FULL_WRITE) begin
            memory_response.bvalid = 0;
            memory_response.rvalid = 0;
            check_base_write_pair(64'h00801200, 256'h4444);
            step();
        end
        base_request.awvalid = 0;
        base_request.wvalid = 0;
        write_return(0, 7'h65, 0, 1);
        read_return(0, 7'h7f, 1, 0, 256'hace004, 1);
        step();
        write_return(0, 7'h05, 0, 1);
        read_return(0, 7'h7e, 1, 0, 256'hace005, 1);
        step();
        memory_response.bvalid = 0;
        read_return(0, 7'h61, 1, 0, 256'hace006, 1);
        step();
        memory_response.rvalid = 0;
        #1;
        if (!idle || protocol_fault) $fatal(1, "valid interleaved transactions did not drain");

        // An invalid return ID blocks new requests and does not retire
        // a real outstanding transaction or escape to either requester.
        read_offer(1, 64'h00f40020, 0, 7'h7d);
        check_read_offer(1, 64'h00f40020, 0, 1);
        step();
        download_request.arvalid = 0;
        read_offer(0, 64'h00809000, 0, 7'h12);
        memory_response.rvalid = 1;
        memory_response.rid = 7'd9;
        memory_response.rlast = 1;
        #1;
        if (memory_request.rready || memory_request.arvalid || base_response.rvalid || download_response.rvalid)
            $fatal(1, "unexpected R ID was exposed or issued new work");
        step();
        if (!protocol_fault || idle) $fatal(1, "invalid R ID did not retain a fault");
        base_request.arvalid = 0;
        read_return(1, 7'h7d, 1, 0, 256'h1234, 1);
        step();
        memory_response.rvalid = 0;
        bounce_reset();

        // A malformed RLAST stalls that return and a spurious B never
        // frees a partially accepted W-first DMA command.
        memory_response.arready = 1;
        memory_response.wready = 1;
        read_offer(0, 64'h0080a000, 1, 7'h35);
        upload_request.wvalid = 1;
        upload_request.wdata = 256'hca7e;
        upload_request.wstrb = 32'h0000_ffff;
        check_read_offer(0, 64'h0080a000, 1, 1);
        step();
        base_request.arvalid = 0;
        upload_request.wvalid = 0;
        upload_request.bready = 1;
        base_request.rready = 1;
        memory_response.rvalid = 1;
        memory_response.rid = 0;
        memory_response.rlast = 1;
        memory_response.bvalid = 1;
        memory_response.bid = 1;
        #1;
        if (memory_request.rready || memory_request.bready || base_response.rvalid || upload_response.bvalid)
            $fatal(1, "corrupt RLAST or premature B escaped to a client");
        step();
        if (!protocol_fault) $fatal(1, "wrong RLAST and premature B did not stop new grants");
        memory_response.bvalid = 0;
        upload_request.awvalid = 1;
        upload_request.awaddr = 64'h00400020;
        upload_request.awid = 7'h7e;
        memory_response.awready = 1;
        read_return(0, 7'h35, 0, 0, 256'h101, 1);
        if (!upload_response.awready || memory_request.wvalid || memory_request.awid != 1)
            $fatal(1, "fault abandoned a partial transaction instead of safely draining it");
        step();
        upload_request.awvalid = 0;
        write_return(1, 7'h7e, 0, 1);
        read_return(0, 7'h35, 1, 0, 256'h102, 1);
        step();
        memory_response.rvalid = 0;
        memory_response.bvalid = 0;
        #1;
        if (!protocol_fault || idle) $fatal(1, "fault cleared without a coordinated reset");
        // With a full queue, retire the old head and accept only the
        // replacement AW. The tail slot may hold its new ID before W
        // arrives, without publishing it ahead of older B responses.
        bounce_reset();
        memory_response.awready = 1;
        memory_response.wready = 1;
        base_request.bready = 1;
        base_write_pair(64'h1000, 7'h13, 256'h12);
        check_base_write_pair(64'h1000, 256'h12);
        step();
        base_write_pair(64'h1020, 7'h42, 256'h34);
        check_base_write_pair(64'h1020, 256'h34);
        step();
        base_write_pair(64'h1040, 7'h71, 256'h56);
        memory_response.wready = 0;
        write_return(0, 7'h13, 0, 1);
        if (DEFER_FULL_WRITE) begin
            if (base_response.awready || base_response.wready)
                $fatal(1, "full queue released AW before the B retirement edge");
            step();
            memory_response.bvalid = 0;
            #1;
        end
        if (!base_response.awready || base_response.wready)
            $fatal(1, "full-queue replacement did not accept AW alone");
        step();
        base_request.awvalid = 0;
        base_request.awid = 7'h00;
        write_return(0, 7'h42, 2, 1);
        if (base_response.wready)
            $fatal(1, "replacement W accepted while stopped");
        step();
        memory_response.bvalid = 0;
        @(posedge clk);
        @(negedge clk);
        memory_response.wready = 1;
        #1;
        if (!base_response.wready || protocol_fault)
            $fatal(1, "replacement W did not resume after both old B replies");
        step();
        base_request.wvalid = 0;
        write_return(0, 7'h71, 0, 1);
        step();
        memory_response.bvalid = 0;
        #1;
        if (!idle || protocol_fault) $fatal(1, "split full-depth write did not drain");
        $display("BANK_SPLIT_FULL_PASS");

        $display("HAWKEYE_DMA_BANK_ARBITER_PASS independent AW and W, interleaved returns, original IDs, stalls, credits and fault isolation");
        $finish;
    end

    initial begin
        #5000;
        $fatal(1, "bank arbiter model watchdog");
    end
endmodule
