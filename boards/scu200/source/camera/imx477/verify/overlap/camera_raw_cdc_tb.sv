`timescale 1ns/1ps
module camera_raw_cdc_tb;
    logic codec_clk = 0, pcie_clk = 0;
    always #2.667 codec_clk = !codec_clk;
    always #4 pcie_clk = !pcie_clk;

    logic codec_reset = 1, pcie_online = 0;
    logic codec_raw_desc_valid = 0, codec_raw_desc_slot, codec_raw_desc_ready;
    logic [63:0] codec_raw_desc_base, codec_raw_desc_frame_id;
    logic pcie_raw_desc_valid, pcie_raw_desc_slot, pcie_raw_desc_ready = 0;
    logic [63:0] pcie_raw_desc_base, pcie_raw_desc_frame_id;
    logic pcie_raw_release_valid = 0, pcie_raw_release_slot, pcie_raw_release_good;
    logic [63:0] pcie_raw_release_frame_id;
    logic pcie_raw_release_ready;
    logic codec_raw_release_valid, codec_raw_release_slot, codec_raw_release_good;
    logic [63:0] codec_raw_release_frame_id;
    logic codec_raw_release_ready = 0;
    camera_raw_cdc dut (.*);

    task automatic enqueue_descriptor(input logic slot, input logic [63:0] base, id);
        @(negedge codec_clk);
        codec_raw_desc_valid = 1;
        {codec_raw_desc_slot, codec_raw_desc_base, codec_raw_desc_frame_id} = {slot,base,id};
        do @(posedge codec_clk); while (!codec_raw_desc_ready);
        @(negedge codec_clk);
        codec_raw_desc_valid = 0;
    endtask

    task automatic dequeue_descriptor(input logic slot, input logic [63:0] base, id);
        wait(pcie_raw_desc_valid);
        repeat(3) @(negedge pcie_clk);
        if ({pcie_raw_desc_slot, pcie_raw_desc_base, pcie_raw_desc_frame_id} !== {slot,base,id})
            $fatal(1, "wrong/stale source descriptor");
        pcie_raw_desc_ready=1;
        @(negedge pcie_clk);
        pcie_raw_desc_ready=0;
    endtask

    task automatic enqueue_release(input logic slot, input logic [63:0] id);
        @(negedge pcie_clk);
        pcie_raw_release_valid=1;
        {pcie_raw_release_slot, pcie_raw_release_good, pcie_raw_release_frame_id} = {slot,1'b1,id};
        do @(posedge pcie_clk); while (!pcie_raw_release_ready);
        @(negedge pcie_clk);
        pcie_raw_release_valid=0;
    endtask

    task automatic dequeue_release(input logic slot, input logic [63:0] id);
        wait(codec_raw_release_valid);
        repeat(3) @(negedge codec_clk);
        if ({codec_raw_release_slot, codec_raw_release_good, codec_raw_release_frame_id} !== {slot,1'b1,id})
            $fatal(1, "wrong/stale release");
        codec_raw_release_ready=1;
        @(negedge codec_clk);
        codec_raw_release_ready=0;
    endtask

    task automatic bring_up;
        repeat(20) @(negedge pcie_clk);
        @(negedge codec_clk);
        codec_reset=0;
        @(negedge pcie_clk);
        pcie_online=1;
        repeat(15) @(negedge pcie_clk);
    endtask

    initial begin
        bring_up();
        enqueue_descriptor(0,64'h8400_0000,100);
        enqueue_descriptor(1,64'h84c0_0000,101);
        dequeue_descriptor(0,64'h8400_0000,100);
        dequeue_descriptor(1,64'h84c0_0000,101);
        enqueue_release(0,100);
        dequeue_release(0,100);

        // Deliberately leave events in both directions across reset.
        enqueue_descriptor(0,64'h8400_0000,102);
        enqueue_release(1,101);
        @(negedge pcie_clk);
        pcie_online=0;
        @(negedge codec_clk);
        codec_reset=1;
        bring_up();
        if (pcie_raw_desc_valid || codec_raw_release_valid) $fatal(1,"stale event survived reset");

        enqueue_descriptor(0,64'h8400_0000,108);
        dequeue_descriptor(0,64'h8400_0000,108);
        enqueue_release(0,108);
        dequeue_release(0,108);
        $display("CAM5_RAW_CDC_PASS");
        $finish;
    end
    initial begin #10000; $fatal(1,"CDC simulation timeout"); end
endmodule
