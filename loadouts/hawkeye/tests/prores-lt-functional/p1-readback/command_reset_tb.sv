`timescale 1ns/1ps
module command_reset_tb #(parameter bit LOCAL_RELEASE = 0);
    logic a_memory_clk = 0;
    always #2.5 a_memory_clk = ~a_memory_clk;

    logic a_memory_reset_n = 0, calibrated = 0;
    wire a_memory_ready = calibrated && a_memory_reset_n;
    logic a_command_read = 0, a_command_write = 0, a_amm_ready = 0;
    logic [24:0] a_command_address;
    logic [255:0] a_command_data;
    logic [31:0] a_command_byteenable;
    logic [6:0] a_command_burst;
    wire a_command_ready, a_command_valid, a_command_empty, a_launch_write;
    wire a_amm_read, a_amm_write;
    wire [24:0] a_amm_address;
    wire [255:0] a_amm_writedata;
    wire [31:0] a_amm_byteenable;
    wire [6:0] a_amm_burstcount;

    `include "p1_command_queue.svh"

    task automatic step;
        @(posedge a_memory_clk);
        @(negedge a_memory_clk);
    endtask

    task automatic release_reset;
        a_memory_reset_n = 1;
        calibrated = 1;
        #0.5;
        if (a_command_ready == LOCAL_RELEASE || a_command_valid)
            $fatal(1, "initial queue readiness did not match its reset release");
        if (LOCAL_RELEASE) begin
            step();
            #0.5;
            if (a_command_ready || a_command_valid) $fatal(1, "queue released on its first clock");
            step();
            #0.5;
            if (!a_command_ready || a_command_valid) $fatal(1, "queue did not release on its second clock");
        end
    endtask

    task automatic offer(input bit write, input logic [7:0] tag);
        a_command_read = !write;
        a_command_write = write;
        a_command_address = {17'h00129, tag};
        a_command_data = {32{tag}};
        a_command_byteenable = {4{tag}};
        a_command_burst = tag[6:0];
    endtask

    task automatic accept;
        #0.5;
        if (!a_command_ready) $fatal(1, "queue refused an offered command while space was available");
        step();
        a_command_read = 0;
        a_command_write = 0;
    endtask

    task automatic check_command(input bit write, input logic [7:0] tag);
        #0.5;
        if (!a_command_valid || a_amm_read != !write || a_amm_write != write ||
            a_amm_address != {17'h00129, tag} || a_amm_writedata != {32{tag}} ||
            a_amm_byteenable != {4{tag}} || a_amm_burstcount != tag[6:0])
            $fatal(1, "queued native command changed, duplicated or left out of order");
    endtask

    initial begin
        repeat (2) @(negedge a_memory_clk);
        release_reset();
        offer(0, 8'h31);
        accept();
        offer(1, 8'h42);
        accept();
        check_command(0, 8'h31);
        if (a_command_ready || a_command_empty) $fatal(1, "full stalled queue admitted a third command");
        step();
        check_command(0, 8'h31);
        step();
        a_amm_ready = 1;
        step();
        check_command(1, 8'h42);
        step();
        #0.5;
        if (!a_command_empty || a_command_valid) $fatal(1, "two native commands did not drain exactly once");

        a_amm_ready = 0;
        offer(0, 8'h53);
        accept();
        offer(1, 8'h64);
        accept();
        check_command(0, 8'h53);
        offer(1, 8'h75);
        #0.5;
        a_memory_reset_n = 0;
        #0.5;
        if (a_command_ready || a_command_valid || a_amm_read || a_amm_write || !a_command_empty)
            $fatal(1, "warm reset did not immediately suppress transfers and clear both commands");
        repeat (2) step();
        release_reset();
        accept();
        check_command(1, 8'h75);
        step();
        a_amm_ready = 1;
        step();
        #0.5;
        if (!a_command_empty || a_command_valid) $fatal(1, "reset recovered a stale command or duplicated the pending one");
        $display("P1_COMMAND_RESET_PASS release_edges=%0d immediate_assert=1 warm_flush=2 ordered_commands=3 backpressure=1",
                 LOCAL_RELEASE ? 2 : 0);
        $finish;
    end

    initial begin
        #1000;
        $fatal(1, "command reset test timed out");
    end
endmodule
