`timescale 1ns/1ps
module b_response_tb #(parameter bit BUFFERED = 0);
    import hawkeye_mem_pkg::*;
    logic clk = 0, reset_n = 0;
    always #2.5 clk = ~clk;

    mem_request_t base_request = '0, upload_request = '0, download_request = '0;
    mem_response_t memory_response = '0;
    wire mem_request_t memory_request;
    wire mem_response_t base_response, upload_response, download_response;
    wire idle, protocol_fault, base_read_empty;
    hawkeye_dma_bank_arbiter #(.WRITE_DEPTH(2)) dut (.*);

    localparam logic [8:0] EXPECTED_BASE [3] = '{9'h161, 9'h0b6, 9'h043};
    int base_count = 0, upload_count = 0;
    logic stalled = 0;
    logic [8:0] stalled_b;

    always @(posedge clk) begin
        if (!reset_n) stalled <= 0;
        else begin
            if (download_response.bvalid) $fatal(1, "write response routed to C2H");
            if (stalled && (!base_response.bvalid || {base_response.bresp, base_response.bid} != stalled_b))
                $fatal(1, "a stalled codec response changed");
            stalled <= base_response.bvalid && !base_request.bready;
            stalled_b <= {base_response.bresp, base_response.bid};
            if (base_response.bvalid && base_request.bready) begin
                if (base_count >= 3 || {base_response.bresp, base_response.bid} != EXPECTED_BASE[base_count])
                    $fatal(1, "codec write response %0d lost or reordered its ID/status", base_count);
                base_count <= base_count + 1;
            end
            if (upload_response.bvalid && upload_request.bready) begin
                if (upload_count != 0 || {upload_response.bresp, upload_response.bid} != 9'h1fc)
                    $fatal(1, "upload write response lost its ID/status or duplicated");
                upload_count <= upload_count + 1;
            end
        end
    end

    task automatic step;
        @(posedge clk);
        @(negedge clk);
    endtask

    task automatic bounce_reset;
        reset_n = 0;
        memory_response = '0;
        base_request = '0;
        upload_request = '0;
        step();
        reset_n = 1;
        memory_response.awready = 1;
        memory_response.wready = 1;
        #1;
        if (!idle || protocol_fault || base_response.bvalid || upload_response.bvalid || !base_read_empty)
            $fatal(1, "reset did not flush the arbiter");
    endtask

    task automatic send_write(input bit upload, input logic [6:0] id, input bit aw, w);
        if (upload) begin
            upload_request.awid = id;
            upload_request.awvalid = aw;
            upload_request.wvalid = w;
        end else begin
            base_request.awid = id;
            base_request.awvalid = aw;
            base_request.wvalid = w;
        end
        #1;
        if (memory_request.awvalid != aw || memory_request.wvalid != w ||
            (aw && (memory_request.awid != {6'd0, upload} ||
                    !(upload ? upload_response.awready : base_response.awready))) ||
            (w && !(upload ? upload_response.wready : base_response.wready)))
            $fatal(1, "the arbiter did not accept the expected write channel and owner");
        step();
        {base_request.awvalid, base_request.wvalid} = '0;
        {upload_request.awvalid, upload_request.wvalid} = '0;
    endtask

    task automatic offer_b(input logic [6:0] id, input logic [1:0] status);
        memory_response.bvalid = 1;
        memory_response.bid = id;
        memory_response.bresp = status;
        #1;
    endtask

    task automatic reject_b(input logic [6:0] id);
        offer_b(id, 2);
        if (memory_request.bready || base_response.bvalid || upload_response.bvalid)
            $fatal(1, "unknown write response escaped to a client");
        step();
        if (!protocol_fault || idle) $fatal(1, "unknown write response failed to latch a fault");
    endtask

    initial begin
        repeat (2) @(negedge clk);
        bounce_reset();
        send_write(0, 7'h61, 1, 0);
        send_write(0, 7'h0d, 0, 1);
        send_write(0, 7'h36, 1, 1);
        send_write(1, 7'h0a, 0, 1);
        send_write(1, 7'h7c, 1, 0);
        offer_b(1, 3);
        if (memory_request.bready || !upload_response.bvalid || upload_response.bid != 7'h7c ||
            base_response.bvalid)
            $fatal(1, "stalled upload response did not retain its owner and ID");
        step();
        upload_request.bready = 1;
        #1;
        if (!memory_request.bready) $fatal(1, "upload response ready path changed");
        step();
        offer_b(0, 2);
        if (memory_request.bready != BUFFERED || base_response.bvalid == BUFFERED)
            $fatal(1, "codec response register did not isolate input and output handshakes");
        step();

        if (BUFFERED) begin
            offer_b(0, 1);
            if (!memory_request.bready || !base_response.bvalid || base_response.bid != 7'h61)
                $fatal(1, "second response did not enter the spare slot");
            step();
            memory_response.bvalid = 0;
            send_write(0, 7'h43, 1, 1);
            offer_b(0, 0);
            if (memory_request.bready || idle) $fatal(1, "full response buffer ignored backpressure");
            step();
            base_request.bready = 1;
            #1;
            if (memory_request.bready) $fatal(1, "consumer ready reached the full buffer input combinationally");
            step();
            #1;
            if (!memory_request.bready) $fatal(1, "response credit did not reopen after consuming a slot");
            step();
            memory_response.bvalid = 0;
            #1;
            if (idle || !base_response.bvalid) $fatal(1, "arbiter became idle with a buffered write response");
            step();
        end else begin
            base_request.bready = 1;
            send_write(0, 7'h43, 1, 1);
            offer_b(0, 1);
            step();
            offer_b(0, 0);
            step();
            memory_response.bvalid = 0;
        end
        #1;
        if (base_count != 3 || upload_count != 1 || !idle || protocol_fault)
            $fatal(1, "valid responses did not drain cleanly");

        base_request.bready = 0;
        send_write(0, 7'h03, 1, 1);
        offer_b(0, 3);
        step();
        bounce_reset();
        reject_b(0);
        bounce_reset();
        send_write(0, 7'h05, 1, 1);
        reject_b(4);
        bounce_reset();
        $display("P4_REGISTERED_B_PASS buffered=%0d codec=3 upload=1 stall=1 split_writes=1 fault_cases=2 reset_flush=1",
                 BUFFERED);
        $finish;
    end

    initial begin
        #1000;
        $fatal(1, "write response simulation timed out");
    end
endmodule
