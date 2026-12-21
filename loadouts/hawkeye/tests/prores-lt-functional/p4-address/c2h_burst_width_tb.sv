`timescale 1ns/1ps
module c2h_burst_width_tb #(parameter int READ_BEATS = 8);
    import hawkeye_mem_pkg::*;
    localparam int PCM_BYTES = 3149860;
    localparam logic [63:0] HOST = 64'h1_0000_0fe0;
    localparam logic [63:0] SOURCE = 64'h0100_0000;
    localparam logic [31:0] MARKER = 32'h8ad0_b9f3;
    localparam logic [6:0] READ_ID = 7'h7d;

    logic clk = 0, mem_clk = 0, reset_n = 0;
    always #2 clk = !clk;
    always #2.5 mem_clk = !mem_clk;
    logic bus_master = 1, cmd_valid = 0, lease_granted = 0, done_ready = 0;
    logic cmd_ready, lease_held, tx_valid, tx_sop, tx_eop, tx_issue, done_valid, quarantine;
    logic [1:0] tx_empty;
    logic [255:0] tx_tlp;
    logic [2:0] status;
    logic [31:0] lease_length = 0, cmd_host_span = 0;
    mem_request_t core_request, mem_request;
    mem_response_t core_response, mem_response;

    logic [7:0] fixture[PCM_BYTES];
    int byte_count, read_latency, core_cycles = 0, mem_cycles = 0;
    int mem_left, mem_offset, mem_first_cycle, issued_bytes, ar_count, r_count, max_burst;
    int current_host_offset, pending_host_bytes, marker_count, accepted_tlps, wait_for_return;
    bit patterned_stalls, malformed, tx_held;
    logic [259:0] held_tx;

    hawkeye_dma_c2h engine (
        .clk, .reset_n, .link_up(1'b1), .bus_master, .config_valid(1'b1), .requester_id(16'h0200),
        .cmd_valid, .lease_granted, .lease_bank(1'b0), .lease_slot(1'b0), .lease_length,
        .cmd_ready, .lease_held, .cmd_host_base(HOST), .cmd_host_span, .cmd_marker(MARKER),
        .mem_bank(), .mem_request(core_request), .mem_response(core_response),
        .tx_valid, .tx_sop, .tx_eop, .tx_offer(), .tx_issue, .tx_empty, .tx_tlp,
        .done_valid, .quarantine, .done_ready, .status
    );

    hawkeye_c2h_burst_read_cdc crossing (
        .core_clk(clk), .mem_clk, .reset_n, .core_request, .core_response, .mem_request, .mem_response
    );

    function automatic logic [7:0] sample(input int offset);
        if (offset >= byte_count) return 8'hda;
        if (byte_count == PCM_BYTES) return fixture[offset];
        return 8'(offset * 53 + 17);
    endfunction

    assign tx_issue = tx_valid && (!patterned_stalls || core_cycles % 13 >= 3);
    always_comb begin
        mem_response = '0;
        mem_response.arready = mem_left == 0 && (!patterned_stalls || mem_cycles % 11 >= 3);
        mem_response.rvalid = mem_left != 0 && mem_cycles >= mem_first_cycle;
        mem_response.rid = READ_ID;
        mem_response.rlast = (mem_left == 1) ^ (malformed && r_count == 0);
        for (int lane = 0; lane < 32; lane++)
            mem_response.rdata[8*lane +: 8] = sample(mem_offset + lane);
    end

    always @(posedge mem_clk) begin : memory_words
        int beats, expected;
        mem_cycles <= mem_cycles + 1;
        if (!reset_n) begin
            mem_left <= 0;
            mem_offset <= 0;
            mem_first_cycle <= 0;
            issued_bytes <= 0;
            ar_count <= 0;
            r_count <= 0;
            max_burst <= 0;
        end else if (mem_request.arvalid && mem_response.arready) begin
            beats = int'(mem_request.arlen) + 1;
            expected = (byte_count - issued_bytes + 31) / 32;
            if (expected > READ_BEATS) expected = READ_BEATS;
            if (!lease_granted || beats != expected || mem_request.araddr != SOURCE + 64'(issued_bytes) ||
                int'(mem_request.araddr[11:0]) + beats * 32 > 4096 || mem_request.arid != READ_ID)
                $fatal(1, "incorrect, premature or page-crossing AR at byte %0d", issued_bytes);
            mem_left <= beats;
            mem_offset <= issued_bytes;
            mem_first_cycle <= mem_cycles + read_latency;
            issued_bytes <= issued_bytes + 32 * beats;
            ar_count <= ar_count + 1;
            if (beats > max_burst) max_burst <= beats;
        end else if (mem_response.rvalid && mem_request.rready) begin
            mem_left <= mem_left - 1;
            mem_offset <= mem_offset + 32;
            r_count <= r_count + 1;
        end
    end

    task automatic check_bytes(input logic [127:0] data, input int count, offset);
        for (int lane = 0; lane < 16; lane++) begin
            if (lane < count && data[lane*8 +: 8] !== sample(offset + lane))
                $fatal(1, "wrong posted payload byte at %0d", offset + lane);
            if (lane >= count && data[lane*8 +: 8] !== 8'd0)
                $fatal(1, "tail payload padding leaked at %0d", offset + lane);
        end
    endtask

    always @(posedge clk) begin : posted_packets
        int bytes, dwords;
        logic [63:0] address;
        logic [3:0] first_be, last_be, valid_tail;
        core_cycles <= core_cycles + 1;
        if (!reset_n || (cmd_valid && cmd_ready)) begin
            current_host_offset <= 0;
            pending_host_bytes <= 0;
            marker_count <= 0;
            accepted_tlps <= 0;
            wait_for_return <= 0;
            tx_held <= 0;
            held_tx <= 0;
        end else begin
            if (lease_held && core_request.rready && !core_response.rvalid)
                wait_for_return <= wait_for_return + 1;
            if (tx_held && (!tx_valid || held_tx !== {tx_sop, tx_eop, tx_empty, tx_tlp}))
                $fatal(1, "posted TLP changed under backpressure");
            tx_held <= tx_valid && !tx_issue;
            held_tx <= {tx_sop, tx_eop, tx_empty, tx_tlp};
            if (tx_valid && tx_issue) begin
                if (!lease_granted || marker_count != 0)
                    $fatal(1, "TLP appeared outside the fenced result lease");
                if (tx_sop) begin
                    if (pending_host_bytes != 0 || tx_tlp[31:24] != 8'h60 || tx_tlp[63:48] != 16'h0200)
                        $fatal(1, "invalid posted header or out-of-order continuation");
                    dwords = int'(tx_tlp[9:0]);
                    address = {tx_tlp[95:64], tx_tlp[127:96]};
                    if (current_host_offset == byte_count) begin
                        if (!(tx_eop && tx_empty == 1 && dwords == 1 && tx_tlp[39:32] == 8'h0f &&
                              tx_tlp[159:128] == MARKER && address == HOST + 64'((byte_count + 31) & ~31) &&
                              mem_left == 0 && r_count == (byte_count + 31) / 32))
                            $fatal(1, "marker preceded data or used the wrong address");
                        marker_count <= 1;
                    end else begin
                        bytes = byte_count - current_host_offset;
                        if (bytes > 32) bytes = 32;
                        valid_tail = bytes % 4 == 0 ? 4'hf : 4'( (1 << (bytes % 4)) - 1 );
                        first_be = bytes <= 4 ? valid_tail : 4'hf;
                        last_be = bytes <= 4 ? 4'h0 : valid_tail;
                        if (dwords != (bytes + 3) / 4 || address != HOST + 64'(current_host_offset) ||
                            int'(address[11:0]) + dwords * 4 > 4096 ||
                            tx_eop != (bytes <= 16) || tx_empty != (dwords <= 2 ? 2'd1 : 2'd0) ||
                            tx_tlp[39:32] != {last_be, first_be})
                            $fatal(1, "invalid posted payload header at byte %0d", current_host_offset);
                        check_bytes(tx_tlp[255:128], bytes <= 16 ? bytes : 16, current_host_offset);
                        if (bytes > 16) pending_host_bytes <= bytes - 16;
                        current_host_offset <= current_host_offset + (bytes <= 16 ? bytes : 16);
                        accepted_tlps <= accepted_tlps + 1;
                    end
                end else begin
                    if (!tx_eop || pending_host_bytes == 0 || tx_empty != (pending_host_bytes <= 8 ? 2'd3 : 2'd2))
                        $fatal(1, "invalid second TLP beat at byte %0d", current_host_offset);
                    check_bytes(tx_tlp[127:0], pending_host_bytes, current_host_offset);
                    current_host_offset <= current_host_offset + pending_host_bytes;
                    pending_host_bytes <= 0;
                end
            end
        end
    end

    task automatic reset_case;
        @(negedge clk);
        reset_n = 0;
        bus_master = 1;
        cmd_valid = 0;
        lease_granted = 0;
        done_ready = 0;
        repeat (10) @(negedge clk);
        reset_n = 1;
        repeat (10) @(negedge clk);
    endtask

    task automatic launch(input int length, latency, input bit stall, bad_r);
        @(negedge clk);
        byte_count = length;
        lease_length = 32'(length);
        cmd_host_span = 32'(((length + 31) & ~31) + 4);
        read_latency = latency;
        patterned_stalls = stall;
        malformed = bad_r;
        cmd_valid = 1;
        lease_granted = 0;
        repeat (5) begin
            @(negedge clk);
            if (cmd_ready || lease_held || core_request.arvalid || tx_valid)
                $fatal(1, "readout began before the producer fence granted the lease");
        end
        lease_granted = 1;
        @(negedge clk);
        cmd_valid = 0;
        if (!lease_held) $fatal(1, "fenced result command did not start");
    endtask

    task automatic verify_success(input int length, latency, input bit stall, measured);
        int start_cycle, total_cycles, needed;
        reset_case();
        launch(length, latency, stall, 0);
        start_cycle = core_cycles;
        while (!done_valid) @(negedge clk);
        total_cycles = core_cycles - start_cycle;
        needed = (length + 31) / 32;
        if (status != 0 || quarantine || !lease_held || marker_count != 1 || current_host_offset != length ||
            pending_host_bytes != 0 || accepted_tlps != needed || r_count != needed ||
            ar_count != (needed + READ_BEATS - 1) / READ_BEATS)
            $fatal(1, "final read accounting or publication differed");
        if (measured)
            $display("C2H_WIDTH_PCM beats=%0d latency=%0d bytes=%0d cycles=%0d reads=%0d returned=%0d wait=%0d max_burst=%0d",
                     READ_BEATS, latency, length, total_cycles, ar_count, r_count, wait_for_return, max_burst);
        repeat (3) @(negedge clk);
        if (!done_valid || !lease_held || cmd_ready || tx_valid) $fatal(1, "completion was not held until ACK");
        done_ready = 1;
        @(negedge clk);
        done_ready = 0;
        if (lease_held || done_valid || !cmd_ready) $fatal(1, "acknowledged result did not release");
    endtask

    task automatic verify_fault(input bit bad_r);
        reset_case();
        launch(513, 24, 1, bad_r);
        if (!bad_r) begin
            wait (ar_count == 1);
            @(negedge clk);
            bus_master = 0;
        end
        while (!done_valid) @(negedge clk);
        if (!quarantine || status != (bad_r ? 3'd5 : 3'd2) || current_host_offset != 0 || marker_count != 0)
            $fatal(1, "fault exposed payload or marker instead of quarantining");
    endtask

    initial begin : campaign
        string path;
        int fd, lengths[9] = '{1, 4, 17, 31, 33, 257, 513, 4095, 4129};
        if (!$value$plusargs("pcm=%s", path)) $fatal(1, "expected +pcm path");
        fd = $fopen(path, "rb");
        if (fd == 0 || $fread(fixture, fd) != PCM_BYTES) $fatal(1, "unable to load exact PCM picture");
        $fclose(fd);
        verify_success(PCM_BYTES, 8, 0, 1);
        verify_success(PCM_BYTES, 24, 0, 1);
        foreach (lengths[i]) verify_success(lengths[i], 24, 1, 0);
        verify_fault(1);
        verify_fault(0);
        $display("C2H_WIDTH_PASS beats=%0d tails=9 malformed=1 owner_loss=1", READ_BEATS);
        $finish;
    end

    initial begin
        #30_000_000;
        $fatal(1, "C2H burst comparison watchdog");
    end
endmodule
