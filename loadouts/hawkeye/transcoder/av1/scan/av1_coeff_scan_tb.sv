`timescale 1ns/1ps

module av1_coeff_scan_tb #(parameter int SIZE = 32);
    logic clk = 0, rst = 1;
    logic in_valid = 0, in_ready, in_last;
    logic [4:0] in_x, in_y;
    logic signed [20:0] in_level [0:3];
    logic block_valid, block_ready = 0, block_error;
    logic [10:0] block_eob;
    logic coeff_valid, coeff_ready = 0, coeff_last;
    logic signed [20:0] coeff_level;
    logic [9:0] coeff_index;
    logic [4:0] coeff_x, coeff_y;
    logic [83:0] levels;
    logic [11:0] held_header;
    logic [41:0] held_coeff;
    bit header_stalled, coeff_stalled;
    int stall_cycles = 0, cycle = 0, blocks = 0, coefficients = 0;
    int fixture, group_count, read_ok;
    int input_x, input_y, last, expected_eob, expected_error, x, y, level;
    string filename;

    av1_coeff_scan #(.SIZE(SIZE)) dut (.*);
    for (genvar lane = 0; lane < 4; lane++) assign in_level[lane] = levels[lane*21+:21];
    always #5 clk = ~clk;

    always @(posedge clk) begin
        if (!rst) begin
            if (header_stalled && (!block_valid || held_header !== {block_error, block_eob}))
                $fatal(1, "header changed while stalled");
            if (coeff_stalled && (!coeff_valid || held_coeff !== {coeff_last, coeff_index, coeff_x, coeff_y, coeff_level}))
                $fatal(1, "coefficient changed while stalled");
            header_stalled = block_valid && !block_ready;
            coeff_stalled = coeff_valid && !coeff_ready;
            held_header = {block_error, block_eob};
            held_coeff = {coeff_last, coeff_index, coeff_x, coeff_y, coeff_level};
            if (header_stalled || coeff_stalled) stall_cycles++;
            if (cycle++ > 25000) $fatal(1, "scan timed out");
        end
    end

    initial begin
        if (!$value$plusargs("VECTORS=%s", filename)) $fatal(1, "scan fixture required");
        fixture = $fopen(filename, "r");
        if (fixture == 0) $fatal(1, "could not open scan fixture");
        repeat (2) @(negedge clk);
        rst = 0;
        read_ok = $fscanf(fixture, "%d %d %d", group_count, expected_eob, expected_error);
        while (read_ok == 3) begin
            for (int group_index = 0; group_index < group_count; group_index++) begin
                if ($fscanf(fixture, "%d %d %d %h", input_x, input_y, last, levels) != 4)
                    $fatal(1, "invalid scan test input");
                {in_x, in_y, in_last} = {5'(input_x), 5'(input_y), 1'(last)};
                in_valid = 1;
                do @(posedge clk); while (!in_ready);
                @(negedge clk);
                in_valid = 0;
                if (group_index % 11 == 0) @(negedge clk);
            end
            repeat (3) @(negedge clk);
            block_ready = 1;
            @(posedge clk);
            if (!block_valid || block_error !== 1'(expected_error) || block_eob !== 11'(expected_eob))
                $fatal(1, "block %0d expected EOB %0d and error %0d, got %0d and %0d",
                       blocks, expected_eob, expected_error, block_eob, block_error);
            @(negedge clk);
            block_ready = 0;
            for (int index = expected_eob - 1; index >= 0; index--) begin
                if ($fscanf(fixture, "%d %d %d", x, y, level) != 3) $fatal(1, "missing expected coefficient");
                if (index % 7 == 0) repeat (2) @(negedge clk);
                coeff_ready = 1;
                @(posedge clk);
                if (!coeff_valid || coeff_index !== 10'(index) || coeff_last !== (index == 0) ||
                    {coeff_x, coeff_y} !== {5'(x), 5'(y)} || coeff_level !== 21'(level))
                    $fatal(1, "block %0d scan position %0d mismatched", blocks, index);
                @(negedge clk);
                coeff_ready = 0;
                coefficients++;
            end
            if (coeff_valid || !in_ready) $fatal(1, "scan failed to release its input after a block");
            blocks++;
            read_ok = $fscanf(fixture, "%d %d %d", group_count, expected_eob, expected_error);
        end
        if (blocks < 7 || stall_cycles == 0) $fatal(1, "scan coverage missing");
        $display("TEST_PASS size=%0d blocks=%0d coefficients=%0d stalled_cycles=%0d", SIZE, blocks, coefficients, stall_cycles);
        $finish;
    end
endmodule
