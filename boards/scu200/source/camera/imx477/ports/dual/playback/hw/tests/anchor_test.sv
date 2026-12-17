`timescale 1ns/1ps
// Exercise the staged Drone 2 AV1 anchor from 16x16 coefficient rows
// through the variable-length RAM and back to the next picture's predictor.
// Run with anchor.sh. No camera, decoder or external frame store is used.
module anchor_test;
    localparam int BLOCKS = 120 * 68;  // 1920 x 1088 including bottom padding
    localparam int CAPACITY = 112 * 1024 * 8;
    // 24 predictor bits + 36 one-bit zeroes + 26 two-bit extensions
    // for signed ones gives 112 bits. Use an extra one in 1792 blocks
    // to reach the exact limit. One more extension must force a new key.
    localparam int EXTRAS = (CAPACITY - BLOCKS * 112) / 2;
    typedef enum {LITERALS, EXACT, OVERFULL} pattern_t;

    logic clk = 0, reset = 1, accept_last = 0, restart = 0;
    logic take_block = 0, save_block = 0, start_plane = 0;
    logic transfer_row = 0, plane_done = 0;
    logic [1:0] plane = 0;
    logic [7:0] dc_pixel = 0;
    logic [11:0] bottom_sum = 0;
    logic [287:0] coeff = 0;
    wire key, available, busy;
    wire [7:0] worker_dc;
    wire [359:0] reference_levels;
    anchor_blocks #(.KEY_PERIOD(120)) dut (.*);
    always #2 clk = ~clk;

    function automatic logic signed [9:0] level(input int b, j, input pattern_t pattern);
        // Each lane visits every signed 10-bit value, including -512.
        // Flatten rows in order, independently of the RTL's index formula.
        if (pattern == LITERALS) return 10'(b + j * 53 + 511);
        if (j < 26 || (j == 26 && (b < EXTRAS || (pattern == OVERFULL && b == BLOCKS-1))))
            return (b[0] ^ j[0]) ? -10'sd1 : 10'sd1;
        return 0;
    endfunction

    task automatic finish_frame(input logic expected_key);
        if (busy !== 0) $fatal(1, "Cache busy at end of frame");
        accept_last = 1;
        @(negedge clk);
        accept_last = 0;
        if (key !== expected_key) $fatal(1, "Expected key=%b, got %b", expected_key, key);
    endtask

    task automatic write_block(input int b, input pattern_t pattern);
        int j, wait_cycles;
        if (key !== 1) $fatal(1, "Key expected before write");
        plane = 0;
        start_plane = 1;
        dc_pixel = 8'(b * 91 + 27);
        @(negedge clk);
        start_plane = 0;
        j = 0;
        for (int r = 0; r < 16; r++) begin
            transfer_row = 0;
            if ((r + b) % 7 == 0) @(negedge clk);
            transfer_row = 1;
            coeff = '0;
            for (int c = 0; c < 8-r; c++) begin
                coeff[c*18+:18] = 18'(level(b, j, pattern));
                j++;
            end
            @(negedge clk);
        end
        transfer_row = 0;
        if (j != 36) $fatal(1, "Incomplete input triangle");
        plane = 1;
        plane_done = 1;
        bottom_sum = {1'b0, 8'(b * 67 + 7), 3'b0};
        @(negedge clk);
        plane = 2;
        bottom_sum = {1'b0, 8'(b * 113 + 29), 3'b0};
        @(negedge clk);
        plane_done = 0;
        save_block = 1;
        @(negedge clk);
        save_block = 0;
        wait_cycles = 0;
        while (busy && wait_cycles < 64) begin
            @(negedge clk);
            wait_cycles++;
        end
        if (busy !== 0) $fatal(1, "Write timeout at block %0d", b);
        if (dut.cache.overflow !== (b == BLOCKS-1 && pattern == OVERFULL))
            $fatal(1, "Unexpected overflow state at block %0d, pattern %0d", b, pattern);
    endtask

    task automatic read_block(input int b, input pattern_t pattern);
        int wait_cycles;
        wait_cycles = 0;
        while (!available && wait_cycles < 64) begin
            @(negedge clk);
            wait_cycles++;
        end
        if (key !== 0 || available !== 1) $fatal(1, "Read timeout at block %0d", b);
        repeat (b % 3) @(negedge clk);
        plane = 0;
        take_block = 1;
        @(negedge clk);
        take_block = 0;
        if (worker_dc !== 8'(b * 91 + 27)) $fatal(1, "Wrong Y DC at block %0d", b);
        plane = 1;
        @(negedge clk);
        if (worker_dc !== 8'(b * 67 + 7)) $fatal(1, "Wrong U at block %0d", b);
        plane = 2;
        @(negedge clk);
        if (worker_dc !== 8'(b * 113 + 29)) $fatal(1, "Wrong V at block %0d", b);
        for (int j = 0; j < 36; j++) begin
            if (reference_levels[j*10+:10] !== level(b, j, pattern))
                $fatal(1, "Block %0d lane %0d read %h, expected %h",
                       b, j, reference_levels[j*10+:10], level(b, j, pattern));
        end
    endtask

    initial begin
        if (dut.cache.BITS != CAPACITY || dut.cache.DEPTH18 != 50973 ||
            dut.cache.END_BITS != 8 || dut.cache.BANKS != 13)
            $fatal(1, "Expected 112 KiB in 13 banks with 8 usable bits in the last word");
        repeat (2) @(negedge clk);
        reset = 0;
        @(negedge clk);

        for (int b = 0; b < 1024; b++) write_block(b, LITERALS);
        repeat (2) begin
            finish_frame(0);
            for (int b = 0; b < 1024; b++) read_block(b, LITERALS);
            if (dut.cache.records !== dut.cache.saved_records)
                $fatal(1, "Unexpected record count after literal sweep");
        end
        $display("ANCHOR_REWIND_PASS 36 lanes x 1024 signed values, two inter reads");

        restart = 1;
        finish_frame(1);
        restart = 0;
        for (int b = 0; b < BLOCKS; b++) write_block(b, EXACT);
        if (dut.cache.addr !== 17'd50972 || dut.cache.offset !== 5'd8 ||
            dut.cache.records !== 13'(BLOCKS)) $fatal(1, "Wrong final address or record count");
        finish_frame(0);
        for (int b = 0; b < BLOCKS; b++) read_block(b, EXACT);
        if (dut.cache.records !== dut.cache.saved_records) $fatal(1, "Extra full frame record");
        $display("ANCHOR_CAPACITY_PASS %0d blocks %0d bits", BLOCKS, CAPACITY);

        restart = 1;
        finish_frame(1);
        restart = 0;
        for (int b = 0; b < BLOCKS; b++) write_block(b, OVERFULL);
        finish_frame(1);
        if (dut.cache.saved_records !== 0) $fatal(1, "Published incomplete anchor");
        write_block(0, LITERALS);
        finish_frame(0);
        read_block(0, LITERALS);
        $display("ANCHOR_OVERFLOW_PASS %0d bits, forced new key, new key readable", CAPACITY+2);
        $display("AV1_ANCHOR_PASS");
        $finish;
    end
endmodule
