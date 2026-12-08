`timescale 1ns/1ps
module read_token_tb #(parameter int READ_DEPTH = 3);
    import hawkeye_mem_pkg::*;

    logic clk = 0, reset_n = 0;
    always #2.5 clk = ~clk;

    mem_request_t base_request = '0, upload_request = '0, download_request = '0;
    mem_response_t memory_response = '0;
    wire mem_request_t memory_request, reference_request;
    wire mem_response_t base_response, upload_response, download_response;
    wire mem_response_t reference_base, reference_upload, reference_download;
    wire idle, protocol_fault, base_read_empty;
    wire reference_idle, reference_fault, reference_empty;

    hawkeye_dma_bank_arbiter #(.READ_DEPTH(READ_DEPTH)) dut (.*);
    hawkeye_dma_bank_arbiter_control #(.READ_DEPTH(READ_DEPTH)) control (
        .clk, .reset_n, .base_request, .upload_request, .download_request, .memory_response,
        .memory_request(reference_request), .base_response(reference_base),
        .upload_response(reference_upload), .download_response(reference_download),
        .idle(reference_idle), .protocol_fault(reference_fault), .base_read_empty(reference_empty)
    );

    int compared_cycles = 0, issued = 0, beats = 0, faults = 0, replacements = 0;

    always @(posedge clk) begin
        if (reset_n) begin
            if ({memory_request, base_response, upload_response, download_response, idle, protocol_fault, base_read_empty} !==
                {reference_request, reference_base, reference_upload, reference_download, reference_idle,
                 reference_fault, reference_empty})
                $fatal(1, "read-token retime changed an interface at cycle %0d", compared_cycles);
            compared_cycles <= compared_cycles + 1;
        end
    end

    task automatic step;
        @(posedge clk);
        @(negedge clk);
    endtask

    task automatic restart;
        reset_n = 0;
        base_request = '0;
        upload_request = '0;
        download_request = '0;
        memory_response = '0;
        step();
        reset_n = 1;
        base_request.rready = 1;
        download_request.rready = 1;
        memory_response.arready = 1;
        memory_response.awready = 1;
        memory_response.wready = 1;
        #1;
        if (!idle || protocol_fault) $fatal(1, "reset did not clear read tokens and fault quarantine");
    endtask

    task automatic start_ar(input bit native_client, input logic [6:0] id, input logic [7:0] length);
        if (native_client) begin
            download_request.arvalid = 1;
            download_request.araddr = 64'h10000 + 64'(id) * 32;
            download_request.arid = id;
            download_request.arlen = length;
        end else begin
            base_request.arvalid = 1;
            base_request.araddr = 64'h20000 + 64'(id) * 32;
            base_request.arid = id;
            base_request.arlen = length;
        end
    endtask

    task automatic issue(input bit native_client, input logic [6:0] id, input logic [7:0] length);
        start_ar(native_client, id, length);
        #1;
        if (!(native_client ? download_response.arready : base_response.arready) || !memory_request.arvalid ||
            memory_request.arid != 7'(native_client) || memory_request.arlen != length)
            $fatal(1, "expected the offered read transaction to issue");
        step();
        base_request.arvalid = 0;
        download_request.arvalid = 0;
        issued++;
    endtask

    task automatic start_r(input logic [6:0] rid, input bit last);
        memory_response.rvalid = 1;
        memory_response.rid = rid;
        memory_response.rlast = last;
        memory_response.rdata = 256'(beats) + 256'd1;
        memory_response.rresp = 2'(beats);
    endtask

    task automatic check_download(input logic [6:0] id, input bit last);
        if (!download_response.rvalid || download_response.rid != id || download_response.rlast != last ||
            download_response.rdata != memory_response.rdata || download_response.rresp != memory_response.rresp)
            $fatal(1, "C2H read response lost its original ID, status, payload or burst length");
    endtask

    task automatic burst(input bit native_client, input logic [6:0] id, input int length,
                         input bit replace_head, input logic [6:0] replacement_id, input bit stall);
        for (int i = 0; i <= length; i++) begin
            start_r(7'(native_client), i == length);
            if (stall && i == 0) begin
                download_request.rready = 0;
                #1;
                check_download(id, i == length);
                if (memory_request.rready) $fatal(1, "C2H consumer stall retired a read beat");
                repeat (3) step();
                download_request.rready = 1;
            end
            if (replace_head && i == length) start_ar(native_client, replacement_id, 1);
            #1;
            if (!memory_request.rready || protocol_fault) $fatal(1, "legal read beat was blocked or faulted");
            if (native_client) check_download(id, i == length);
            if (replace_head && i == length && (!memory_request.arvalid || memory_request.arid != 7'(native_client) ||
                !(native_client ? download_response.arready : base_response.arready)))
                $fatal(1, "full read queue failed to accept a same-edge replacement");
            step();
            memory_response.rvalid = 0;
            base_request.arvalid = 0;
            download_request.arvalid = 0;
            beats++;
        end
        if (replace_head) begin
            replacements++;
            issued++;
        end
    endtask

    task automatic reject_r(input logic [6:0] rid, input bit last, input bit lock_read);
        if (lock_read) begin
            memory_response.arready = 0;
            start_ar(0, 7'h72, 0);
            #1;
            if (!memory_request.arvalid) $fatal(1, "expected a read address to lock during stall");
            step();
        end else begin
            start_ar(0, 7'h72, 0);
        end
        start_r(rid, last);
        upload_request.awvalid = 1;
        upload_request.wvalid = 1;
        memory_response.arready = 1;
        #1;
        if (memory_request.rready || memory_request.awvalid || memory_request.wvalid || download_response.rvalid ||
            memory_request.arvalid != lock_read || base_response.arready != lock_read || protocol_fault)
            $fatal(1, "immediate response quarantine changed or interrupted a locked AR");
        step();
        if (!protocol_fault || idle) $fatal(1, "the read protocol fault did not stick");
        memory_response.rvalid = 0;
        #1;
        if (memory_request.arvalid || memory_request.awvalid || memory_request.wvalid)
            $fatal(1, "a new address or write was granted after quarantine latched");
        faults++;
    endtask

    initial begin
        repeat (2) @(negedge clk);
        restart();
        for (int round_id = 0; round_id < 3; round_id++) begin
            for (int slot = 0; slot < READ_DEPTH; slot++) begin
                issue(0, 7'(slot + 20), 8'(slot % 3));
                issue(1, 7'(slot + 70), 8'((slot + 1) % 4));
            end
            for (int slot = 0; slot < READ_DEPTH; slot++) begin
                burst(0, 7'(slot + 20), slot % 3, slot == 0, 7'h3f, 0);
                burst(1, 7'(slot + 70), (slot + 1) % 4, slot == 0, 7'h71, slot == 0);
            end
            burst(0, 7'h3f, 1, 0, 0, 0);
            burst(1, 7'h71, 1, 0, 0, 1);
            step();
            #1;
            if (!idle || protocol_fault) $fatal(1, "read tokens did not drain after queue wrap");
        end

        issue(1, 7'h7e, 8'hff);
        burst(1, 7'h7e, 255, 0, 0, 1);
        reject_r(1, 1, 0); // Valid RID with no outstanding token.
        restart();
        issue(1, 7'h42, 0);
        reject_r(1, 0, 0); // Missing RLAST on a one-beat burst.
        restart();
        issue(1, 7'h43, 2);
        reject_r(1, 1, 1); // Early RLAST cannot revoke a stalled AR.
        restart();
        issue(1, 7'h44, 0);
        reject_r(7'h41, 1, 0); // A malformed RID with the same low owner bit.
        restart();
        issue(0, 7'h6c, 0);
        burst(0, 7'h6c, 0, 0, 0, 0);
        step();
        #1;
        if (!idle || protocol_fault) $fatal(1, "post-quarantine camera read did not complete");
        $display("P4_READ_TOKEN_PASS depth=%0d cycles=%0d addresses=%0d beats=%0d replacements=%0d faults=%0d",
                 READ_DEPTH, compared_cycles, issued, beats, replacements, faults);
        $finish;
    end

    initial begin
        #30000;
        $fatal(1, "read-token directed comparison timed out");
    end
endmodule
