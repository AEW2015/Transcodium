`timescale 1ns/1ps
module read_accept_tb;
    logic clk = 0, reset_n = 0;
    always #2.5 clk = ~clk;
    logic arvalid = 0, arready, rvalid, rlast, amm_read, returned = 0;
    logic [1:0] rresp;
    logic [6:0] arid, rid;
    logic [63:0] araddr;
    logic trace_packet_accept, expected = 0;
    int requests = 0, sampled = 0, responses = 0, memory_reads = 0, faults = 0;

    hawkeye_emif_read_window #(.RANGE_SIZE(64'h0400_0000)) reader (
        .clk, .reset_n, .calibrated(reset_n), .idle(), .arvalid, .arready, .araddr, .arlen(8'd0), .arid,
        .rvalid, .rready(1'b1), .rlast, .rresp, .rid, .rdata(), .amm_read, .amm_address(),
        .amm_ready(1'b1), .amm_readdatavalid(returned), .amm_readdata(256'd0), .trace_packet_accept
    );
    always @(posedge clk) begin
        returned <= amm_read;
        if (!reset_n) begin
            expected <= 0;
        end else begin
            if (trace_packet_accept !== expected) $fatal(1, "registered packet offer differs from old admission");
            expected <= arvalid && arready && arid == 0 && araddr < 64'd1952;
            if (arvalid && arready) requests <= requests + 1;
            if (trace_packet_accept) sampled <= sampled + 1;
            if (amm_read) memory_reads <= memory_reads + 1;
            if (rvalid) begin
                if (!rlast) $fatal(1, "AR beat metadata changed");
                responses <= responses + 1;
                if (rresp != 0) faults <= faults + 1;
            end
        end
    end

    task automatic offer(input logic [63:0] address, input logic [6:0] identity);
        @(negedge clk);
        arvalid = 1;
        araddr = address;
        arid = identity;
        do @(posedge clk); while (!arready);
        @(negedge clk);
        arvalid = 0;
    endtask

    initial begin
        repeat (4) @(negedge clk);
        reset_n = 1;
        offer(0, 0);
        offer(1920, 0);
        offer(1951, 0);
        offer(1952, 0);
        offer(0, 7'h7f);
        offer(64'h20000000000000, 0);
        repeat (12) @(negedge clk);
        if (requests != 6 || sampled != 3 || responses != 6 || memory_reads != 4 || faults != 2)
            $fatal(1, "look-ahead altered accepted offers, memory reads or faults");
        $display("P8_V2_REGISTERED_OFFER_PASS requests=%0d sampled=%0d reads=%0d returned=%0d decode_errors=%0d",
                 requests, sampled, memory_reads, responses, faults);
        $finish;
    end

    initial begin
        #5000;
        $fatal(1, "registered offer smoke timed out");
    end
endmodule
