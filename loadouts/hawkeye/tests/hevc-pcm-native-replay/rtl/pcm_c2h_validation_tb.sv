`timescale 1ns/1ps
module pcm_c2h_duplex_tb;
    import hawkeye_mem_pkg::*;
    import hawkeye_frame_pkg::*;

    localparam int BYTES = 3_149_811;
    localparam int MARKER_OFFSET = (BYTES + 31) & ~31;
    localparam logic [63:0] HOST = 64'h1_0001_0020;
    localparam logic [31:0] MARKER = 32'h8123_f9d6;

    logic core_clk = 0, a_clk = 0, b_clk = 0;
    logic reset_n = 0, link_up = 1, bus_master = 1, config_valid = 1;
    wire [1:0] memory_clk = {b_clk, a_clk};
    wire [1:0] memory_reset_n = {2{reset_n}};
    always #2 core_clk = !core_clk;
    always #2.5 a_clk = !a_clk;
    always #2.75 b_clk = !b_clk;

    logic [15:0] requester_id = 16'h0200;
    logic [11:0] bar_address = 0;
    logic bar_write = 0, bar_selected, dma_busy;
    logic [31:0] bar_writedata = 0, bar_readdata;
    logic reserve_valid, reserve_bank, reserve_ready = 0, reserve_slot = 0;
    logic [31:0] reserve_length = BYTES;
    frame_tag_t reserve_tag;
    logic release_valid, release_ok, release_ready = 0;
    logic tx_valid, tx_sop, tx_eop, tx_issue;
    logic [1:0] tx_empty;
    logic [255:0] tx_tlp;
    wire mem_request_t bank_request [2];
    wire mem_response_t bank_response [2];
    wire mem_request_t request = bank_request[0];
    mem_response_t response;

    int received = 0, requested = 0, bursts = 0, sim_clocks = 0;
    int beats_left = 0, delay_clocks = 0;
    int chunk = 0, packet_words = 0;
    int injected_fault = 0;
    bit saw_marker = 0, needs_last = 0;
    logic [63:0] aperture;
    realtime begin_transfer, marker_delay;

    hawkeye_dma_c2h_top #(.MEMORY_BANKS(1), .DUAL_SLOT(1'b1), .RESERVE_TIMEOUT(64)) dut (.*);
    assign bank_response[0] = response;
    assign bank_response[1] = '0;
    assign tx_issue = tx_valid && sim_clocks % 7 != 0;
    assign aperture = reserve_slot ? 64'h0150_0000 : 64'h0100_0000;

    function automatic logic [7:0] sample(input int index);
        return 8'(index * 17 + (index >> 9) + (reserve_slot ? 93 : 23));
    endfunction

    always @(posedge a_clk) begin
        if (!reset_n || !dma_busy) begin
            response <= '0;
            requested <= 0;
            bursts <= 0;
            beats_left <= 0;
            delay_clocks <= 0;
        end else begin
            response.arready <= beats_left == 0 && !response.rvalid;
            if (request.arvalid && response.arready) begin
                if (request.araddr != aperture + 64'(requested) || request.arid != 7'h7d ||
                    request.arlen != 8'((BYTES - requested + 31 > 128 ? 4 : (BYTES - requested + 31) / 32) - 1))
                    $fatal(1, "unexpected PCM DDR burst at offset %0d", requested);
                response.arready <= 0;
                beats_left <= int'(request.arlen) + 1;
                bursts <= bursts + 1;
                delay_clocks <= 60;
            end
            if (delay_clocks != 0)
                delay_clocks <= delay_clocks - 1;
            else if (beats_left != 0 && !response.rvalid) begin
                response.rvalid <= 1;
                response.rid <= requested == 32 && injected_fault == 2 ? 7'h01 : 7'h7d;
                response.rresp <= requested == 32 && injected_fault == 1 ? 2'b10 : 2'b00;
                response.rlast <= beats_left == 1 || (requested == 32 && injected_fault == 3);
                for (int lane = 0; lane < 32; lane++)
                    response.rdata[lane * 8 +: 8] <= sample(requested + lane);
            end
            if (request.rready && response.rvalid) begin
                response.rvalid <= 0;
                requested <= requested + 32;
                beats_left <= beats_left - 1;
            end
        end
    end

    always @(posedge core_clk) begin
        sim_clocks <= sim_clocks + 1;
        if (reset_n && bank_request[1].arvalid)
            $fatal(1, "inactive DDR bank accessed");
        if (!reset_n || !dma_busy) begin
            received = 0;
            saw_marker = 0;
            needs_last = 0;
        end else if (tx_issue) begin
            if (saw_marker)
                $fatal(1, "unexpected packet after marker");
            if (tx_sop) begin
                if (needs_last || tx_tlp[31:24] != 8'h60 || tx_tlp[63:48] != requester_id)
                    $fatal(1, "bad posted-write header");
                packet_words = int'(tx_tlp[9:0]);
                if (received == BYTES) begin
                    if ({tx_tlp[95:64], tx_tlp[127:96]} != HOST + 64'(MARKER_OFFSET) || packet_words != 1 ||
                        !tx_eop || tx_empty != 1 || tx_tlp[39:32] != 8'h0f || tx_tlp[159:128] != MARKER)
                        $fatal(1, "bad ordered marker");
                    saw_marker = 1;
                end else begin
                    chunk = (BYTES - received < 32) ? BYTES - received : 32;
                    if ({tx_tlp[95:64], tx_tlp[127:96]} != HOST + 64'(received) ||
                        packet_words != (chunk + 3) / 4 || tx_eop != (packet_words <= 4) ||
                        tx_empty != (packet_words <= 2 ? 1 : 0))
                        $fatal(1, "bad payload extent at byte %0d", received);
                    for (int i = 0; i < 4; i++) begin
                        if (tx_tlp[32+i] != (i < chunk) ||
                            tx_tlp[36+i] != (packet_words > 1 && i + (packet_words - 1) * 4 < chunk))
                            $fatal(1, "bad final-byte enables at byte %0d", received);
                    end
                    for (int i = 0; i < 16 && i < packet_words * 4; i++) begin
                        if (tx_tlp[128+i*8 +: 8] != (i < chunk ? sample(received+i) : 8'd0))
                            $fatal(1, "bad data at byte %0d", received+i);
                    end
                    if (tx_eop) received += chunk;
                    else needs_last = 1;
                end
            end else begin
                if (!needs_last || !tx_eop || tx_empty != (packet_words <= 6 ? 3 : 2))
                    $fatal(1, "bad final payload beat");
                for (int i = 16; i < packet_words * 4; i++) begin
                    if (tx_tlp[(i-16)*8 +: 8] != (i < chunk ? sample(received+i) : 8'd0))
                        $fatal(1, "bad data at byte %0d", received+i);
                end
                received += chunk;
                needs_last = 0;
            end
        end
    end

    task automatic csr_write(input logic [11:0] address, input logic [31:0] data);
        @(negedge core_clk);
        bar_address = address;
        bar_writedata = data;
        bar_write = 1;
        @(negedge core_clk);
        bar_write = 0;
    endtask

    task automatic csr_expect(input logic [11:0] address, input logic [31:0] data);
        bar_address = address;
        #1;
        if (!bar_selected || bar_readdata != data)
            $fatal(1, "CSR 0x%03x returned 0x%08x, expected 0x%08x", address, bar_readdata, data);
    endtask

    task automatic replay(input bit parity);
        reserve_slot = parity;
        csr_write(12'h490, HOST[31:0]);
        csr_write(12'h498, HOST[63:32]);
        csr_write(12'h4a0, MARKER_OFFSET+4);
        csr_write(12'h4a8, MARKER);
        csr_write(12'h4b0, 0);
        csr_write(12'h4b8, 1);
        csr_write(12'h4c0, 0);
        csr_write(12'h4c8, 32'(parity));
        csr_write(12'h4d0, 1);
        if (!reserve_valid || reserve_bank || reserve_tag != {32'd1, 32'd0, 31'd0, parity})
            $fatal(1, "lease identity changed");
        reserve_ready = 1;
        begin_transfer = $realtime;
        @(negedge core_clk);
        reserve_ready = 0;
        wait (saw_marker);
        marker_delay = $realtime - begin_transfer;
        repeat (4) @(negedge core_clk);
        csr_expect(12'h4d8, 3);
        csr_expect(12'h4e0, BYTES);
        if (release_valid || received != BYTES || bursts != (BYTES + 127) / 128)
            $fatal(1, "premature lease release or incomplete output");
        $display("PCM C2H slot=%0d bytes=%0d bursts=%0d marker_ns=%.3f", parity, received, bursts, marker_delay);
        csr_write(12'h4e8, 1);
        repeat (4) @(negedge core_clk);
        if (!release_valid || !release_ok)
            $fatal(1, "host acknowledgement lost the exact lease");
        release_ready = 1;
        @(negedge core_clk);
        release_ready = 0;
        csr_expect(12'h4d8, 0);
        repeat (4) @(negedge core_clk);
    endtask

    task automatic fault_submission(input int fault);
        // Fault zero is a too-small userspace mapping. Other faults occur
        // on the second response in the actual four-beat native burst.
        injected_fault = fault;
        reserve_slot = fault[0];
        csr_write(12'h490, HOST[31:0]);
        csr_write(12'h498, HOST[63:32]);
        csr_write(12'h4a0, MARKER_OFFSET + (fault == 0 ? 3 : 4));
        csr_write(12'h4a8, MARKER);
        csr_write(12'h4b0, 0);
        csr_write(12'h4b8, 1);
        csr_write(12'h4c0, 0);
        csr_write(12'h4c8, 32'(reserve_slot));
        csr_write(12'h4d0, 1);
        if (!reserve_valid) $fatal(1, "fault lease was never requested");
        reserve_ready = 1;
        @(negedge core_clk);
        reserve_ready = 0;
        repeat (120) @(negedge core_clk);
        csr_expect(12'h4d8, fault == 0 ? 32'h107 : 32'h50f);
        if (release_valid || saw_marker || received != 0 || bursts != (fault == 0 ? 0 : 1))
            $fatal(1, "failed C2H published data or marker, or escaped the lease");
        csr_write(12'h4e8, 1);
        repeat (4) @(negedge core_clk);
        if (release_valid != (fault == 0) || (release_valid && release_ok))
            $fatal(1, "C2H fault leaked or acknowledged the wrong lease");
        $display("C2H_FAULT_PASS kind=%0d", fault);
        reset_n = 0;
        repeat (8) @(negedge core_clk);
        reset_n = 1;
    endtask

    initial begin
        repeat (8) @(negedge core_clk);
        reset_n = 1;
        csr_expect(12'h488, 2);
        replay(0);
        replay(1);
        for (int fault = 0; fault < 4; fault++) fault_submission(fault);
        $display("HAWKEYE_PCM_DUPLEX_C2H_PASS");
        $finish;
    end

    initial begin
        #40_000_000;
        $fatal(1, "PCM C2H test timed out");
    end
endmodule
