`timescale 1ns/1ps
module read_head_replace_tb;
    import hawkeye_mem_pkg::*;
    logic clk = 0, reset_n = 0;
    always #5 clk = !clk;
    mem_request_t base_request = '0, upload_request = '0, download_request = '0;
    mem_response_t memory_response = '0;
    wire mem_request_t memory_request;
    wire mem_response_t base_response, upload_response, download_response;
    wire idle, protocol_fault;
    hawkeye_dma_bank_arbiter #(.READ_DEPTH(1), .WRITE_DEPTH(1)) dut (.*);

    task automatic step;
        @(posedge clk);
        @(negedge clk);
    endtask

    initial begin
        repeat (2) step();
        reset_n = 1;
        memory_response.arready = 1;
        base_request.rready = 1;
        base_request.arvalid = 1;
        base_request.araddr = 64'h1000;
        base_request.arid = 7'h71;
        #1;
        if (!base_response.arready) $fatal(1, "empty queue denied first read");
        step();

        base_request.araddr = 64'h1020;
        base_request.arid = 7'h43;
        base_request.arlen = 1;
        memory_response.rvalid = 1;
        memory_response.rlast = 1;
        #1;
        if (!base_response.rvalid || base_response.rid != 7'h71 || !base_response.arready)
            $fatal(1, "retirement edge must show the old ID and accept the replacement request");
        step();

        base_request.arvalid = 0;
        base_request.rready = 0;
        memory_response.rlast = 0;
        #1;
        if (!base_response.rvalid || base_response.rid != 7'h43 || memory_request.rready)
            $fatal(1, "replacement metadata has the wrong ID, length or stalled handshake");
        step();
        base_request.rready = 1;
        #1;
        if (!base_response.rvalid || base_response.rid != 7'h43 || !memory_request.rready)
            $fatal(1, "replacement metadata changed while waiting for ready");
        step();
        memory_response.rlast = 1;
        #1;
        if (!base_response.rvalid || !base_response.rlast || base_response.rid != 7'h43)
            $fatal(1, "replacement burst was not retired with the same ID");
        step();
        memory_response.rvalid = 0;
        #1;
        if (!idle || protocol_fault) $fatal(1, "single-entry read queue did not drain cleanly");
        $display("READ_HEAD_SAME_EDGE_REPLACE_PASS");
        $finish;
    end
endmodule
