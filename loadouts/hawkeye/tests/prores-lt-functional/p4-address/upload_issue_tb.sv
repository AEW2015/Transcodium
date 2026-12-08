`timescale 1ns/1ps
module upload_issue_tb #(parameter bit BUFFERED = 0);
    import hawkeye_mem_pkg::*;
    logic core_clk = 0, memory_clk = 0, reset_n = 0;
    always #2 core_clk = ~core_clk;
    always #2.5 memory_clk = ~memory_clk;

    mem_request_t core_request, base_request, download_request;
    wire mem_request_t upload_request, memory_request;
    mem_response_t memory_response;
    wire mem_response_t core_response, base_response, upload_response, download_response;
    wire idle, protocol_fault, base_read_empty;
    logic normal_ready, manual_aw, manual_w, bad_read;
    int memory_cycle, core_sent, core_stalls, aw_seen, w_seen, b_seen, b_sent;
    int aw_first, w_first;

    hawkeye_dma_write_cdc crossing (
        .core_clk, .memory_clk, .reset_n, .core_request, .core_response,
        .memory_request(upload_request), .memory_response(upload_response)
    );
    hawkeye_dma_bank_arbiter arbiter (
        .clk(memory_clk), .reset_n, .base_request, .upload_request, .download_request,
        .base_response, .upload_response, .download_response, .memory_request, .memory_response,
        .idle, .protocol_fault, .base_read_empty
    );

    function automatic logic [63:0] address(input int index);
        return 64'h80000200 + 64'(index) * 32;
    endfunction

    function automatic logic [6:0] id(input int index);
        return 7'(index * 3 + 5);
    endfunction

    function automatic logic [255:0] payload(input int index);
        logic [255:0] data;
        for (int i = 0; i < 8; i++) data[i*32+:32] = 32'h47d0a1e5 ^ (32'(index) << i) ^ 32'(i);
        return data;
    endfunction

    function automatic logic [31:0] strobe(input int index);
        return 32'hfedcba98 ^ (32'(index) << 8);
    endfunction

    always_comb begin
        base_request = '0;
        download_request = '0;
        memory_response = '0;
        memory_response.awready = manual_aw || (normal_ready && memory_cycle % 11 >= 4);
        memory_response.wready = manual_w || (normal_ready && memory_cycle % 17 >= 8);
        memory_response.bvalid = aw_seen > b_sent && w_seen > b_sent;
        memory_response.bid = 7'd1;
        memory_response.bresp = 2'(b_sent);
        memory_response.rvalid = bad_read;
        memory_response.rid = 7'h60;
    end

    always @(posedge core_clk) begin
        if (!reset_n) begin
            core_sent <= 0;
            core_stalls <= 0;
            b_seen <= 0;
        end else begin
            if (core_response.awready != core_response.wready && core_request.awvalid && core_request.wvalid)
                $fatal(1, "core write pair split before crossing");
            if (core_request.awvalid && core_response.awready) core_sent <= core_sent + 1;
            if (core_request.awvalid && !core_response.awready) core_stalls <= core_stalls + 1;
            if (core_response.bvalid && core_request.bready) begin
                if (core_response.bid != id(b_seen) || core_response.bresp != 2'(b_seen))
                    $fatal(1, "upload response lost or reordered its original ID or status");
                b_seen <= b_seen + 1;
            end
        end
    end

    always @(posedge memory_clk) begin
        if (!reset_n) begin
            memory_cycle <= 0;
            aw_seen <= 0;
            w_seen <= 0;
            b_sent <= 0;
            aw_first <= 0;
            w_first <= 0;
        end else begin
            memory_cycle <= memory_cycle + 1;
            if (memory_request.awvalid && memory_response.awready) begin
                if (memory_request.awid != 7'd1 || memory_request.awaddr != address(aw_seen))
                    $fatal(1, "upload AW lost its owner, order, or address");
                if (aw_seen == w_seen && !(memory_request.wvalid && memory_response.wready))
                    aw_first <= aw_first + 1;
                aw_seen <= aw_seen + 1;
            end
            if (memory_request.wvalid && memory_response.wready) begin
                if (memory_request.wdata != payload(w_seen) || memory_request.wstrb != strobe(w_seen))
                    $fatal(1, "upload W lost its data, strobe, or order");
                if (w_seen == aw_seen && !(memory_request.awvalid && memory_response.awready))
                    w_first <= w_first + 1;
                w_seen <= w_seen + 1;
            end
            if (memory_response.bvalid && memory_request.bready) b_sent <= b_sent + 1;
            if (memory_request.rready || base_response.bvalid || download_response.bvalid)
                $fatal(1, "an unmatched read or the wrong B-channel owner was accepted");
        end
    end

    task automatic reset_crossing;
        @(negedge core_clk);
        reset_n = 0;
        core_request = '0;
        normal_ready = 0;
        manual_aw = 0;
        manual_w = 0;
        bad_read = 0;
        repeat (4) @(negedge memory_clk);
        reset_n = 1;
        repeat (4) @(negedge memory_clk);
        if (!idle || protocol_fault || !base_read_empty || upload_request.awvalid || upload_request.wvalid)
            $fatal(1, "coordinated reset failed to flush the crossing");
    endtask

    task automatic submit_writes(input int count);
        for (int index = 0; index < count; index++) begin
            @(negedge core_clk);
            core_request.awaddr = address(index);
            core_request.awid = id(index);
            core_request.wdata = payload(index);
            core_request.wstrb = strobe(index);
            core_request.awvalid = 1;
            core_request.wvalid = 1;
            do @(posedge core_clk); while (!(core_response.awready && core_response.wready));
        end
        @(negedge core_clk);
        core_request.awvalid = 0;
        core_request.wvalid = 0;
    endtask

    task automatic drain(input int count);
        wait (b_seen == count);
        repeat (10) @(negedge memory_clk);
        if (core_sent != count || aw_seen != count || w_seen != count || b_sent != count ||
            !idle || protocol_fault || !base_read_empty || core_response.bvalid)
            $fatal(1, "upload commands and fences did not drain cleanly");
    endtask

    initial begin
        reset_crossing();
        fork
            submit_writes(31);
            begin
                repeat (32) @(negedge memory_clk);
                if (core_sent != (BUFFERED ? 10 : 8) || crossing.writes.r_binary != (BUFFERED ? 2 : 0) ||
                    core_stalls == 0 || aw_seen != 0 || w_seen != 0)
                    $fatal(1, "local prefetch and full backpressure differed from the expected capacity");
                normal_ready = 1;
                repeat (30) @(negedge core_clk);
                core_request.bready = 1;
            end
        join
        drain(31);
        if (aw_first == 0 || w_first == 0) $fatal(1, "independent AW and W ordering was not exercised");

        // A fault on the first offer must block either memory-side handshake
        // immediately. A locally buffered command is still safe to flush.
        reset_crossing();
        fork
            submit_writes(1);
            begin
                wait (upload_request.awvalid && upload_request.wvalid);
                @(negedge memory_clk);
                manual_aw = 1;
                manual_w = 1;
                bad_read = 1;
                #1;
                if (memory_request.awvalid || memory_request.wvalid)
                    $fatal(1, "an unstarted write was issued on the first fault cycle");
                @(negedge memory_clk);
                bad_read = 0;
                repeat (8) @(negedge memory_clk);
                if (!protocol_fault || aw_seen != 0 || w_seen != 0 || b_sent != 0)
                    $fatal(1, "first-cycle fault did not quarantine the pending write");
            end
        join

        // An AW that was already accepted retains its W owner through a fault.
        // No second command may issue until reset.
        reset_crossing();
        manual_aw = 1;
        core_request.bready = 1;
        fork
            submit_writes(2);
            begin
                wait (aw_seen == 1);
                @(negedge memory_clk);
                bad_read = 1;
                manual_w = 1;
                #1;
                if (memory_request.awvalid || !memory_request.wvalid)
                    $fatal(1, "an accepted AW did not retain the unfinished W through a fault");
                @(negedge memory_clk);
                bad_read = 0;
                wait (b_seen == 1);
                repeat (8) @(negedge memory_clk);
                if (!protocol_fault || aw_seen != 1 || w_seen != 1 || b_sent != 1)
                    $fatal(1, "a locked write did not finish exactly once during quarantine");
            end
        join

        reset_crossing();
        normal_ready = 1;
        core_request.bready = 1;
        submit_writes(5);
        drain(5);
        $display("P4_UPLOAD_ISSUE_PASS buffered=%0d writes=31 split_orders=2 fences=31 blocked_fault=1 locked_fault=1 reset_writes=5", BUFFERED);
        $finish;
    end

    initial begin
        #20000;
        $fatal(1, "upload issue simulation timed out");
    end
endmodule
