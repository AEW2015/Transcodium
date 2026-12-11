`timescale 1ns/1ps

module codec_clock_bridge_tb #(parameter int RESULT_WIDTH = 8);
    localparam int WIDTH = 288;
    logic pcie_clk = 0, codec_clk = 0;
    always #2 pcie_clk = ~pcie_clk;
    always #2.5 codec_clk = ~codec_clk;

    logic pcie_reset = 1, pcie_flush = 0, codec_clock_reset = 1;
    logic pcie_online, codec_reset, pcie_hevc_ready, codec_hevc_valid, codec_hevc_last;
    logic pcie_hevc_valid = 0, pcie_hevc_last = 0, codec_hevc_ready = 0;
    logic [WIDTH-1:0] pcie_hevc_data = 0, codec_hevc_data;
    logic pcie_fence_valid = 0, pcie_fence_good = 0, pcie_fence_ready;
    logic codec_fence_valid, codec_fence_good, codec_fence_ready = 0;

    logic codec_av1_valid = 0, codec_av1_ready, codec_av1_last = 0;
    logic pcie_av1_valid, pcie_av1_ready = 0, pcie_av1_last;
    logic [RESULT_WIDTH-1:0] codec_av1_data = 0, pcie_av1_data;

    codec_clock_bridge #(.INPUT_WIDTH(WIDTH), .RETURN_RESULT_FENCE(1), .RESULT_WIDTH(RESULT_WIDTH)) dut (
        .pcie_clk, .pcie_reset, .pcie_flush, .pcie_online, .pcie_codec_error(),
        .pcie_hevc_valid, .pcie_hevc_ready, .pcie_hevc_data, .pcie_hevc_last,
        .pcie_av1_valid, .pcie_av1_ready, .pcie_av1_data,
        .pcie_av1_last, .pcie_av1_keyframe(),
        .codec_clk, .codec_clock_reset, .codec_reset,
        .codec_error(1'b0), .codec_memory_drained(1'b1),
        .codec_hevc_valid, .codec_hevc_ready, .codec_hevc_data, .codec_hevc_last,
        .codec_av1_valid, .codec_av1_ready, .codec_av1_data,
        .codec_av1_last, .codec_av1_keyframe(1'b0),
        .pcie_fence_valid, .pcie_fence_good, .pcie_fence_ready,
        .codec_fence_valid, .codec_fence_good, .codec_fence_ready
    );

    function automatic logic [WIDTH-1:0] payload(input int seq);
        return {9{32'h8ae65431 ^ 32'(seq)}};
    endfunction

    task automatic send(input int first, count, output int stalled);
        stalled = 0;
        @(negedge pcie_clk);
        for (int i=0; i<count; i++) begin
            pcie_hevc_valid = 1;
            pcie_hevc_data = payload(first+i);
            pcie_hevc_last = i == count-1;
            @(posedge pcie_clk);
            while (!pcie_hevc_ready) begin
                stalled++;
                @(posedge pcie_clk);
            end
            @(negedge pcie_clk);
        end
        pcie_hevc_valid = 0;
    endtask

    task automatic send_result(input logic [16:0] first);
        @(negedge codec_clk);
        for (int i=0; i<3; i++) begin
            codec_av1_valid = 1;
            codec_av1_data = RESULT_WIDTH'(int'(first)+i);
            codec_av1_last = i == 2;
            do @(posedge codec_clk); while (!codec_av1_ready);
            @(negedge codec_clk);
        end
        codec_av1_valid = 0;
    endtask

    task automatic receive_result(input logic [16:0] first);
        wait (pcie_av1_valid);
        repeat (5) begin
            @(negedge pcie_clk);
            if (!pcie_av1_valid || pcie_av1_data !== RESULT_WIDTH'(first) || pcie_av1_last)
                $fatal(1, "Result payload changed during PCIe backpressure");
        end
        pcie_av1_ready = 1;
        for (int i=0; i<3; i++) begin
            do @(posedge pcie_clk); while (!pcie_av1_valid);
            if (pcie_av1_data !== RESULT_WIDTH'(int'(first)+i) || pcie_av1_last !== (i == 2))
                $fatal(1, "Wrong result payload or last flag");
        end
        @(negedge pcie_clk);
        pcie_av1_ready = 0;
    endtask

    task automatic send_fence(input logic good);
        @(negedge pcie_clk);
        pcie_fence_valid = 1;
        pcie_fence_good = good;
        do @(posedge pcie_clk); while (!pcie_fence_ready);
        @(negedge pcie_clk);
        pcie_fence_valid = 0;
    endtask

    task automatic receive_fence(input logic expected);
        wait (codec_fence_valid);
        repeat (5) begin
            @(negedge codec_clk);
            if (!codec_fence_valid || codec_fence_good !== expected)
                $fatal(1, "Result fence changed during codec backpressure");
        end
        codec_fence_ready = 1;
        @(negedge codec_clk);
        codec_fence_ready = 0;
    endtask

    task automatic receive(input int first, count, stall_period);
        int received = 0, cycles = 0;
        @(negedge codec_clk);
        while (received < count) begin
            codec_hevc_ready = stall_period == 0 || cycles % stall_period == 0;
            @(posedge codec_clk);
            if (codec_hevc_valid && codec_hevc_ready) begin
                if (codec_hevc_data !== payload(first+received) || codec_hevc_last !== (received == count-1))
                    $fatal(1, "Wrong beat or packet boundary at index %0d", first+received);
                received++;
            end
            cycles++;
            @(negedge codec_clk);
        end
        // Let the FIFO drain far enough to detect a duplicate.
        codec_hevc_ready = 1;
        repeat (8) begin
            @(posedge codec_clk);
            if (codec_hevc_valid) $fatal(1,"Unexpected extra beat");
        end
        @(negedge codec_clk);
        codec_hevc_ready = 0;
    endtask

    int stalled, flushed;
    initial begin
        repeat (6) @(negedge pcie_clk);
        pcie_reset = 0;
        @(negedge codec_clk);
        codec_clock_reset = 0;
        wait (pcie_online && !codec_reset);
        fork
            send(0, 192, stalled);
            receive(0, 192, 3);
        join
        if (!stalled) $fatal(1,"Missing FIFO backpressure");
        send_fence(1);
        send_fence(0);
        receive_fence(1);
        receive_fence(0);
        send_fence(1);
        wait (codec_fence_valid);
        send_result(17'h10021);
        wait (pcie_av1_valid);

        // Fill the FIFO with no codec reads and flush while the skid entry
        // holds old data. A new packet must start at exactly its first beat.
        flushed = 0;
        @(negedge pcie_clk);
        pcie_hevc_valid = 1;
        pcie_hevc_data = payload(1000);
        pcie_hevc_last = 0;
        while (pcie_hevc_ready) begin
            @(posedge pcie_clk);
            if (pcie_hevc_ready) flushed++;
            @(negedge pcie_clk);
        end
        if (flushed <= 64) $fatal(1,"Flush did not cover the staged beats");
        pcie_hevc_valid = 0;
        pcie_flush = 1;
        @(negedge pcie_clk);
        pcie_flush = 0;
        wait (!pcie_online);
        wait (pcie_online && !codec_reset);
        repeat (8) begin
            @(negedge codec_clk);
            if (codec_fence_valid || pcie_av1_valid) $fatal(1, "Stale result or fence survived the flush");
        end
        send_fence(0);
        receive_fence(0);
        fork
            send(2000, 64, stalled);
            receive(2000, 64, 2);
        join
        fork
            send_result(17'h10134);
            receive_result(17'h10134);
        join
        $display("CODEC_CLOCK_BRIDGE_PIPELINE_PASS flushed=%0d result_width=%0d", flushed, RESULT_WIDTH);
        $finish;
    end

    initial begin
        #30000;
        $fatal(1,"Clock bridge regression timed out");
    end
endmodule
