`timescale 1ns/1ps

module bank_a_write_response_tb;
    logic memory_clk = 0, codec_clk = 0;
    logic memory_rst = 1, codec_rst = 1;
    always #3 memory_clk = ~memory_clk;
    always #5 codec_clk = ~codec_clk;

    logic bvalid = 0, bready, c_bvalid, c_bready = 0;
    logic [8:0] bpayload = 0, c_bpayload;
    int sent, received, codec_cycle, last_delivery, stalled_cycles;
    int epoch = 0;
    logic verify_stream = 0;

    surface_axi_clock_bridge dut (
        .codec_clk(codec_clk), .codec_rst(codec_rst), .memory_clk(memory_clk), .memory_rst(memory_rst),
        .c_arvalid(1'b0), .c_arready(), .c_araddr('0), .c_arlen('0),
        .c_rvalid(), .c_rlast(), .c_rready(1'b1), .c_rresp(), .c_rid(), .c_rdata(),
        .c_awvalid(1'b0), .c_awready(), .c_awaddr('0),
        .c_wvalid(1'b0), .c_wready(), .c_wdata('0), .c_wstrb('0),
        .c_bvalid(c_bvalid), .c_bready(c_bready), .c_bresp(c_bpayload[1:0]), .c_bid(c_bpayload[8:2]),
        .arvalid(), .arready(1'b1), .araddr(), .arlen(),
        .rvalid(1'b0), .rlast(1'b0), .rready(), .rresp('0), .rid('0), .rdata('0),
        .awvalid(), .awready(1'b1), .awaddr(),
        .wvalid(), .wready(1'b1), .wdata(), .wstrb(),
        .bvalid(bvalid), .bready(bready), .bresp(bpayload[1:0]), .bid(bpayload[8:2])
    );

    function automatic logic [8:0] response(int sequence_number, int generation);
        return 9'(53 * sequence_number + 173 * generation);
    endfunction

    task automatic send_responses(int count);
        for (int i = 0; i < count; i++) begin
            @(negedge memory_clk);
            bvalid = 1;
            bpayload = response(i, epoch);
            do @(posedge memory_clk); while (!bready);
            sent++;
        end
        @(negedge memory_clk);
        bvalid = 0;
    endtask

    always @(posedge memory_clk) begin
        if (!memory_rst && bvalid && !bready) stalled_cycles++;
    end

    always @(posedge codec_clk) begin
        codec_cycle++;
        if (!codec_rst && verify_stream && c_bvalid && c_bready) begin
            if (c_bpayload !== response(received, epoch))
                $fatal(1, "B response %0d expected %h got %h", received, response(received, epoch), c_bpayload);
            if (received > 0 && received < 16 && codec_cycle != last_delivery + 1)
                $fatal(1, "the prefilled CDC must sustain one response per codec clock");
            last_delivery = codec_cycle;
            received++;
        end
    end

    initial begin
        // Leave old-generation responses pending across the coordinated reset.
        repeat (3) @(negedge memory_clk);
        memory_rst = 0;
        @(negedge codec_clk);
        codec_rst = 0;
        send_responses(24);
        repeat (8) @(negedge codec_clk);
        if (!c_bvalid || sent != 24) $fatal(1, "reset coverage requires queued responses");
        memory_rst = 1;
        codec_rst = 1;
        repeat (3) @(negedge memory_clk);
        memory_rst = 0;
        @(negedge codec_clk);
        codec_rst = 0;
        for (int i = 0; i < 8; i++) begin
            @(negedge codec_clk);
            if (c_bvalid) $fatal(1, "a pre-reset B response survived");
        end

        epoch = 1;
        sent = 0;
        verify_stream = 1;
        fork
            send_responses(192);
            begin
                // Fill both the CDC and any elastic stages, then wrap the FIFO under varying stalls.
                repeat (80) @(negedge codec_clk);
                if (!c_bvalid || stalled_cycles == 0) $fatal(1, "backpressure coverage requires a full FIFO");
                c_bready = 1;
                repeat (16) @(negedge codec_clk);
                for (int cycle = 0; received < 192; cycle++) begin
                    c_bready = (cycle % 23 < 5) || (cycle % 7 == 6);
                    @(negedge codec_clk);
                end
                c_bready = 1;
            end
        join
        repeat (8) @(negedge codec_clk);
        if (sent != 192 || received != 192 || c_bvalid) $fatal(1, "B response totals differ");
        $display("BANK_A_WRITE_RESPONSE_PASS sent=%0d checked=%0d reset_discarded=24 contiguous=16 stalled=%0d",
                 sent, received, stalled_cycles);
        $finish;
    end

    initial begin
        #100000;
        $fatal(1, "B response test timed out");
    end
endmodule
