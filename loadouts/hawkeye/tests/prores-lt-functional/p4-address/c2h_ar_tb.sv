`timescale 1ns/1ps

module c2h_ar_tb;
    import hawkeye_mem_pkg::*;
    logic core_clk = 0, mem_clk = 0, reset_n = 1;
    always #2 core_clk = !core_clk;
    always #2.5 mem_clk = !mem_clk;

    mem_request_t core_request, mem_request;
    mem_response_t core_response, mem_response;
    hawkeye_c2h_burst_read_cdc dut (.*);

    int addresses = 0, returned = 0;
    always @(posedge mem_clk) if (reset_n && mem_request.arvalid && mem_response.arready) ++addresses;
    always @(posedge core_clk) if (reset_n && core_response.rvalid && core_request.rready) ++returned;

    task automatic reset_bridge;
        @(negedge core_clk);
        core_request = '0;
        mem_response = '0;
        reset_n = 0;
        repeat (5) @(negedge core_clk);
        reset_n = 1;
        repeat (5) @(negedge core_clk);
        if (mem_request.arvalid || core_response.rvalid || !core_response.arready)
            $fatal(1, "CDC reset did not drain both directions");
    endtask

    task automatic offer(input logic [63:0] address, input logic [7:0] length, input logic [6:0] id);
        @(negedge core_clk);
        {core_request.arvalid, core_request.araddr, core_request.arlen, core_request.arid} = {1'b1, address, length, id};
        do @(posedge core_clk); while (!core_response.arready);
        @(negedge core_clk);
        core_request.arvalid = 0;
        core_request.araddr = ~address;
        core_request.arlen = '1;
        core_request.arid = ~id;
    endtask

    task automatic hold_and_accept(input logic [63:0] address, input logic [7:0] length, input logic [6:0] id);
        repeat (5) begin
            @(negedge mem_clk);
            if ({mem_request.arvalid, mem_request.araddr, mem_request.arlen, mem_request.arid} !== {1'b1, address, length, id})
                $fatal(1, "stalled AR lost VALID or changed payload");
        end
        mem_response.arready = 1;
        @(negedge mem_clk);
        mem_response.arready = 0;
        if (mem_request.arvalid) $fatal(1, "AR was issued twice");
    endtask

    task automatic return_beat(input logic [255:0] data, input logic [6:0] id,
                               input logic [1:0] status, input bit last);
        @(negedge mem_clk);
        {mem_response.rvalid, mem_response.rdata, mem_response.rid, mem_response.rresp, mem_response.rlast} =
            {1'b1, data, id, status, last};
        do @(posedge mem_clk); while (!mem_request.rready);
        @(negedge mem_clk);
        mem_response.rvalid = 0;
    endtask

    task automatic receive_beat(input logic [255:0] data, input logic [6:0] id,
                                input logic [1:0] status, input bit last);
        do @(negedge core_clk); while (!core_response.rvalid);
        repeat (2) begin
            if ({core_response.rvalid, core_response.rdata, core_response.rid, core_response.rresp, core_response.rlast}
                    !== {1'b1, data, id, status, last})
                $fatal(1, "stalled R lost VALID or changed payload");
            @(negedge core_clk);
        end
        core_request.rready = 1;
        @(negedge core_clk);
        core_request.rready = 0;
    endtask

    task automatic exact_bursts;
        logic [63:0] address;
        logic [6:0] id;
        for (int count = 1; count <= 8; ++count) begin
            address = 64'h1040_0020 + 64'(8192 * count);
            id = 7'(17 + count);
            offer(address, 8'(count - 1), id);
            wait (mem_request.arvalid);
            hold_and_accept(address, 8'(count - 1), id);
            for (int beat = 0; beat < count; ++beat)
                return_beat({224'd0, 32'(count * 97 + beat)}, id, 0, beat == count - 1);
            core_request.arlen = 0;
            if (core_response.arready)
                $fatal(1, "new core AR accepted before existing debt retired");
            for (int beat = 0; beat < count; ++beat)
                receive_beat({224'd0, 32'(count * 97 + beat)}, id, 0, beat == count - 1);
        end
    endtask

    task automatic bad_reply(input logic [6:0] id, input logic [1:0] status, input bit last);
        reset_bridge();
        offer(64'h2100, 0, 7'h23);
        wait (mem_request.arvalid);
        hold_and_accept(64'h2100, 0, 7'h23);
        return_beat(256'habc0, id, status, last);
        receive_beat(256'habc0, id, status, last);
        core_request.arlen = 0;
        @(negedge mem_clk);
        mem_response.rvalid = 1;
        repeat (8) begin
            @(negedge mem_clk);
            if (mem_request.rready || core_response.rvalid || core_response.arready)
                $fatal(1, "bad R was not isolated after forwarding the first failure");
        end
    endtask

    initial begin
        reset_bridge();
        exact_bursts();
        if (addresses != 8 || returned != 36) $fatal(1, "unexpected normal transaction totals");

        // Present an orphan before AR can leave the asynchronous queue.
        reset_bridge();
        @(negedge mem_clk);
        mem_response.rvalid = 1;
        offer(64'h10a0, 0, 7'h21);
        repeat (8) begin
            @(negedge mem_clk);
            if (mem_request.arvalid || mem_request.rready) $fatal(1, "orphan R did not block the unpresented AR");
        end

        // Once AR has been presented, an orphan may quarantine responses but must not withdraw AR.
        reset_bridge();
        offer(64'h10c0, 1, 7'h22);
        wait (mem_request.arvalid);
        repeat (2) @(negedge mem_clk);
        mem_response.rvalid = 1;
        hold_and_accept(64'h10c0, 1, 7'h22);
        repeat (4) begin
            @(negedge mem_clk);
            if (mem_request.rready || core_response.rvalid) $fatal(1, "orphan R crossed the quarantine");
        end

        bad_reply(7'h24, 0, 1);
        bad_reply(7'h23, 2, 1);
        bad_reply(7'h23, 0, 0);
        reset_bridge();
        exact_bursts();
        if (addresses != 20 || returned != 75) $fatal(1, "unexpected cumulative transaction totals");
        $display("P4_C2H_AR_PASS requests=20 responses=75 burst_lengths=1_to_8 stalled_ar=1 stalled_r=1 fault_cases=5 reset_recovery=1");
        $finish;
    end

    initial #30000 $fatal(1, "C2H address test timeout");
endmodule
