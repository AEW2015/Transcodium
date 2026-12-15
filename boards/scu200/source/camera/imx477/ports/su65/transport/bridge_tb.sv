`timescale 1ns/1ps
// Test the actual XPM FIFOs with unrelated phases, backpressure and a flush
// while both packet directions are occupied.
module bridge_tb;
    `include "test_width.svh"
    function automatic logic [RW-1:0] sample(input int i);
        logic [63:0] value;
        value = 64'hb187_44e9_1793_d5c7 ^ {i[7:0],i[23:0],i[15:0],i[15:0]};
        // Send a byte-sized prefix, followed by 64-bit raw result words.
        sample = RW'(i < 33 ? {4'd1,56'd0,value[7:0]} : {4'd8,value});
    endfunction
    logic pcie_clk = 0, codec_clk = 0;
    always #4 pcie_clk = !pcie_clk;
    initial begin #0.701; forever #2.667 codec_clk = !codec_clk; end
    logic pcie_reset = 1, pcie_flush = 0, codec_clock_reset = 1;
    logic codec_memory_drained = 1, codec_error = 0;
    logic pcie_hevc_valid = 0, pcie_av1_ready = 0;
    logic codec_hevc_ready = 0, codec_av1_valid = 0;
    logic [RW-1:0] codec_av1_data;
    logic codec_av1_keyframe, codec_av1_last;
    wire pcie_online, pcie_codec_error, pcie_hevc_ready, pcie_av1_valid;
    wire codec_reset, codec_hevc_valid, codec_hevc_last, codec_av1_ready;
    wire [287:0] codec_hevc_data;
    wire [RW-1:0] pcie_av1_data;
    wire pcie_av1_last, pcie_av1_keyframe;
    codec_clock_bridge #(.INPUT_WIDTH(288), .RESULT_WIDTH(RW), .WAIT_MEMORY_DRAIN(1)) dut(
        .pcie_hevc_data({32'hf,224'b0,32'h336d6163}), .pcie_hevc_last(1'b1),
        .pcie_fence_valid(1'b0), .pcie_fence_good(1'b0), .pcie_fence_ready(),
        .codec_fence_valid(), .codec_fence_good(), .codec_fence_ready(1'b0), .*);

    task automatic push_token;
        @(negedge pcie_clk);
        pcie_hevc_valid = 1;
        do @(posedge pcie_clk); while (!pcie_hevc_ready);
        @(negedge pcie_clk);
        pcie_hevc_valid = 0;
    endtask

    task automatic send_result(input int count);
        for (int i=0; i<count; i++) begin
            @(negedge codec_clk);
            codec_av1_valid = 1;
            codec_av1_data = sample(i);
            codec_av1_last = i == count-1;
            codec_av1_keyframe = (i % 7) == 0;
            do @(posedge codec_clk); while (!codec_av1_ready);
        end
        @(negedge codec_clk);
        codec_av1_valid = 0;
    endtask

    initial begin #200000; $fatal(1,"Timeout waiting for token, byte or reset"); end
    initial begin
        repeat (30) @(negedge pcie_clk);
        pcie_reset = 0;
        @(negedge codec_clk);
        codec_clock_reset = 0;
        wait(pcie_online);
        push_token();
        send_result(16);
        wait(codec_hevc_valid && pcie_av1_valid);
        @(negedge codec_clk);
        codec_memory_drained = 0;
        @(negedge pcie_clk);
        pcie_flush = 1;
        @(negedge pcie_clk);
        pcie_flush = 0;
        wait(codec_reset);
        repeat (32) begin
            @(posedge pcie_clk);
            if (pcie_online || pcie_hevc_ready || pcie_av1_valid)
                $fatal(1,"Early release before LPDDR drain");
        end
        @(negedge codec_clk);
        codec_memory_drained = 1;
        wait(pcie_online);
        repeat (12) begin
            @(posedge pcie_clk);
            if (pcie_av1_valid || codec_hevc_valid) $fatal(1,"Stale data after flush");
        end
        fork
            begin repeat (96) push_token(); end
            begin
                repeat (96) begin
                    repeat (6) @(negedge codec_clk);
                    codec_hevc_ready = 1;
                    do @(posedge codec_clk); while (!codec_hevc_valid);
                    if (codec_hevc_last !== 1 || codec_hevc_data !== 0) $fatal(1,"Bad token");
                    @(negedge codec_clk);
                    codec_hevc_ready = 0;
                end
            end
            send_result(1025);
            begin
                for (int i=0; i<1025; i++) begin
                    if (i%9 == 0) repeat (5) @(negedge pcie_clk);
                    @(negedge pcie_clk);
                    pcie_av1_ready = 1;
                    do @(posedge pcie_clk); while (!pcie_av1_valid);
                    if (pcie_av1_data !== sample(i) ||
                        pcie_av1_last !== (i == 1024) || pcie_av1_keyframe !== (i%7 == 0))
                        $fatal(1,"Incorrect output at %0d", i);
                    @(negedge pcie_clk);
                    pcie_av1_ready = 0;
                end
            end
        join
        repeat (20) @(posedge pcie_clk);
        if (pcie_av1_valid || codec_hevc_valid) $fatal(1,"Duplicate output");
        $display("SU65_BRIDGE_PASS tokens=96 beats=1025 width=%0d drain_flush=1", RW);
        $finish;
    end
endmodule
