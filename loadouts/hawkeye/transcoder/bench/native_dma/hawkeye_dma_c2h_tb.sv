`timescale 1ns/1ps
module hawkeye_dma_c2h_tb #(
    parameter bit TEST_WIDE = 0
);
    import hawkeye_mem_pkg::*;
    logic clk = 0, reset_n = 0, link_up = 1, bus_master = 1, config_valid = 1;
    always #2 clk = !clk;
    logic [15:0] requester_id = 16'h0200;
    logic cmd_valid = 0, lease_granted = 0, lease_bank = 0, lease_slot = 0;
    logic [31:0] lease_length = 0;
    logic cmd_ready, lease_held;
    logic [63:0] cmd_host_base = 0;
    logic [31:0] cmd_host_span = 0, cmd_marker = 32'h8ad0b9f3;
    logic mem_bank, tx_valid, tx_sop, tx_eop, tx_issue, tx_data_offer;
    logic [1:0] tx_empty;
    logic [255:0] tx_tlp;
    logic done_valid, quarantine, done_ready = 0;
    logic [2:0] status;
    mem_request_t mem_request;
    mem_response_t mem_response, bridge_response;
    logic force_error = 0, tx_pause = 0;
    logic amm_read, amm_write, amm_ready, amm_readdatavalid;
    logic [24:0] amm_address;
    logic [6:0] amm_burstcount;
    logic [255:0] amm_readdata;
    int clocks = 0, reads = 0, copied = 0, packet_words, packet_bytes, current_offset, markers = 0;
    localparam int HOST_BYTES = TEST_WIDE ? 131104 : 256;
    logic [7:0] host [0:HOST_BYTES-1];
    logic waiting_last = 0;
    logic [7:0] enabled_bytes;

    hawkeye_dma_c2h #(.WATCHDOG_LIMIT(128)) dut (.*);
    hawkeye_emif_batch #(.MEM_WIDTH(256), .MEM_ADDR_WIDTH(25), .READ_WINDOW(2),
                         .RANGE_SIZE(64'h1000000), .INTERLEAVE_READS(1'b1)) bridge (
        .clk, .reset_n, .calibrated(1'b1), .idle(),
        .awvalid(mem_request.awvalid), .awready(bridge_response.awready),
        .awaddr(mem_request.awaddr), .awid(mem_request.awid),
        .wvalid(mem_request.wvalid), .wready(bridge_response.wready),
        .wdata(mem_request.wdata), .wstrb(mem_request.wstrb),
        .bvalid(bridge_response.bvalid), .bready(mem_request.bready),
        .bresp(bridge_response.bresp), .bid(bridge_response.bid),
        .arvalid(mem_request.arvalid), .arready(bridge_response.arready),
        .araddr(mem_request.araddr), .arlen(mem_request.arlen), .arid(mem_request.arid),
        .rvalid(bridge_response.rvalid), .rready(mem_request.rready),
        .rlast(bridge_response.rlast), .rresp(bridge_response.rresp), .rid(bridge_response.rid), .rdata(bridge_response.rdata),
        .amm_read, .amm_write, .amm_ready, .amm_address, .amm_burstcount,
        .amm_writedata(), .amm_byteenable(), .amm_readdatavalid, .amm_readdata
    );
    always_comb begin
        mem_response = bridge_response;
        if (force_error) mem_response.rresp = 2'b10;
    end
    assign amm_ready = clocks % 7 != 1;
    assign tx_issue = tx_valid && !tx_pause && clocks % 4 != 0;

    function automatic logic [7:0] media_byte(input int position);
        return 8'(position*17 + 11);
    endfunction

    // The native bridge requests the leased result one aligned beat at a time.
    always @(posedge clk) begin
        clocks <= clocks + 1;
        amm_readdatavalid <= reset_n && amm_read && amm_ready;
        if (!reset_n) reads <= 0;
        else if (amm_read && amm_ready) begin
            if (amm_address != 25'h05a000 + 25'(reads) || amm_burstcount != 1 || amm_write)
                $fatal(1, "C2H read escaped the leased range");
            for (int i = 0; i < 32; i++)
                amm_readdata[8*i +: 8] <= media_byte(reads * 32 + i);
            reads <= reads + 1;
        end
    end

    // Decode the native posted writes exactly as a host would apply byte enables.
    always @(posedge clk) begin
        if (!reset_n) begin
            copied = 0;
            markers = 0;
            waiting_last = 0;
            for (int i = 0; i < HOST_BYTES; i++) host[i] = 8'ha5;
        end else if (tx_valid && tx_issue) begin
            if (tx_sop) begin
                if (waiting_last || tx_tlp[31:24] != 8'h60 || tx_tlp[63:48] != requester_id ||
                    {tx_tlp[95:64], tx_tlp[127:96]} < cmd_host_base ||
                    {tx_tlp[95:64], tx_tlp[127:96]} >= cmd_host_base + 64'(cmd_host_span))
                    $fatal(1, "invalid posted-write header");
                current_offset = int'({tx_tlp[95:64], tx_tlp[127:96]} - cmd_host_base);
                packet_words = int'(tx_tlp[9:0]);
                enabled_bytes = tx_tlp[39:32];
                if (current_offset == ((int'(lease_length) + 31) & ~31)) begin
                    if (markers != 0 || copied != int'(lease_length) || packet_words != 1 ||
                        !tx_eop || tx_empty != 1 || tx_tlp[159:128] != cmd_marker || enabled_bytes != 8'h0f)
                        $fatal(1, "marker overtook data or changed");
                    for (int i = 0; i < 4; i++)
                        host[current_offset+i] = tx_tlp[128+8*i +: 8];
                    markers += 1;
                end else begin
                    packet_bytes = int'(lease_length) - copied;
                    if (packet_bytes > 32) packet_bytes = 32;
                    if (current_offset != copied || packet_words != (packet_bytes + 3) / 4 ||
                        tx_eop != (packet_words <= 4) || tx_empty != (packet_words <= 2 ? 1 : 0))
                        $fatal(1, "data address, length, or native end placement mismatch");
                    for (int i = 0; i < 4; i++) begin
                        if (enabled_bytes[i] != (i < packet_bytes) ||
                            enabled_bytes[i+4] != (packet_words > 1 && i + (packet_words-1)*4 < packet_bytes))
                            $fatal(1, "byte enables did not preserve partial DWORD guards");
                    end
                    for (int i = 0; i < 16 && i < packet_words*4; i++) begin
                        if (tx_tlp[128+8*i +: 8] != (i < packet_bytes ? media_byte(copied+i) : 8'd0))
                            $fatal(1, "low payload mismatch");
                        if (i < packet_bytes)
                            host[copied+i] = tx_tlp[128+8*i +: 8];
                    end
                    if (tx_eop) copied += packet_bytes;
                    else waiting_last = 1;
                end
            end else begin
                if (!waiting_last || !tx_eop || tx_empty != (packet_words <= 6 ? 3 : 2))
                    $fatal(1, "invalid final write beat");
                for (int i = 16; i < packet_words*4; i++) begin
                    if (tx_tlp[8*(i-16) +: 8] != (i < packet_bytes ? media_byte(copied+i) : 8'd0))
                        $fatal(1, "high payload mismatch");
                    if (i < packet_bytes)
                        host[copied+i] = tx_tlp[8*(i-16) +: 8];
                end
                waiting_last = 0;
                copied += packet_bytes;
            end
        end
    end

    task automatic reset;
        @(negedge clk);
        reset_n = 0;
        repeat (4) @(negedge clk);
        reset_n = 1;
    endtask

    task automatic launch(input int length, span, input logic [63:0] address);
        @(negedge clk);
        lease_length = 32'(length);
        cmd_host_span = 32'(span);
        cmd_host_base = address;
        cmd_valid = 1;
        #1;
        if (!cmd_ready) $fatal(1, "granted C2H command not accepted");
        @(negedge clk);
        cmd_valid = 0;
    endtask

    task automatic check_done(input int expected, expected_reads, expected_marker, input bit blocked);
        wait (done_valid);
        @(negedge clk);
        if (int'(status) != expected || reads != expected_reads || markers != expected_marker ||
            quarantine != blocked || !lease_held || mem_bank != lease_bank)
            $fatal(1, "C2H wrong terminal state status=%0d reads=%0d markers=%0d", status, reads, markers);
        repeat (3) begin
            @(negedge clk);
            if (!done_valid || cmd_ready) $fatal(1, "C2H completion lost lease under backpressure");
        end
        done_ready = 1;
        @(negedge clk);
        done_ready = 0;
        #1;
        if (done_valid || lease_held != blocked || cmd_ready == blocked)
            $fatal(1, "C2H lease release or quarantine failed");
    endtask

    initial begin
        reset();
        if (cmd_ready) $fatal(1, "unowned output offered C2H");
        lease_granted = 1;
        launch(85, 99, 64'h100001000);
        check_done(1, 0, 0, 0);
        launch(85, 100, 64'h100001000);
        check_done(0, 3, 1, 0);
        for (int i = 0; i < 256; i++)
            if (host[i] != (i < 85 ? media_byte(i) :
                           i >= 96 && i < 100 ? 8'(cmd_marker >> (8*(i-96))) : 8'ha5))
                $fatal(1, "C2H host data or guard wrong at %0d", i);

        reset();
        launch(3, 36, 64'h100001000);
        check_done(0, 1, 1, 0);
        if (host[3] != 8'ha5) $fatal(1, "single DWORD partial byte enable failed");

        if (TEST_WIDE) begin
            reset();
            launch(131073, 131108, 64'h100001000);
            check_done(1, 0, 0, 0);
            launch(262145, 262180, 64'h100001000);
            check_done(1, 0, 0, 0);
            for (int length = 131071; length <= 131072; length++) begin
                reset();
                launch(length, 131076, 64'h100001000);
                check_done(0, 4096, 1, 0);
                if (host[131071] != (length == 131072 ? media_byte(131071) : 8'ha5) ||
                    host[131076] != 8'ha5)
                    $fatal(1, "128 KiB result did not preserve its tail and marker guards");
            end
        end

        reset();
        force_error = 1;
        launch(32, 36, 64'h100001000);
        check_done(5, 1, 0, 1);
        force_error = 0;
        reset();
        launch(32, 36, 64'h100001000);
        wait (tx_valid);
        @(negedge clk);
        bus_master = 0;
        check_done(2, 1, 0, 1);
        $display("HAWKEYE_C2H_PASS leased EMIF bytes, native posted writes, partial DWORD guards, final marker, error quarantine");
        $finish;
    end
    initial begin
        #(TEST_WIDE ? 800000 : 20000);
        $fatal(1, "C2H regression watchdog");
    end
endmodule
