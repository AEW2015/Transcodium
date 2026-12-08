`timescale 1ns/1ps

module av1_coeff_context_tb #(parameter int SIZE = 32);
    logic [4:0] x, y;
    logic [9:0] scan_index;
    logic at_eob;
    logic [20:0] magnitude;
    logic [3:0] right, below, below_right, right_two, below_two;
    logic [4:0] base_context, range_context;
    logic [1:0] base_symbol;
    logic range_present, golomb_present;
    logic [3:0] range_residual;
    logic [20:0] golomb_value;
    logic [38:0] expected;
    int fixture, rows, count, values[17];
    string filename;

    av1_coeff_context #(.SIZE(SIZE)) dut (.*);

    initial begin
        if (!$value$plusargs("VECTORS=%s", filename)) $fatal(1, "context fixture required");
        fixture = $fopen(filename, "r");
        if (fixture == 0) $fatal(1, "could not open context test fixture");
        count = $fscanf(fixture, "%d", values[0]);
        while (count == 1) begin
            for (int field = 1; field < 17; field++)
                if ($fscanf(fixture, "%d", values[field]) != 1) $fatal(1, "truncated context vectors");
            {x, y, scan_index, at_eob, magnitude} = {5'(values[0]), 5'(values[1]), 10'(values[2]),
                                                    1'(values[3]), 21'(values[4])};
            {right, below, below_right, right_two, below_two} = {4'(values[5]), 4'(values[6]), 4'(values[7]),
                                                               4'(values[8]), 4'(values[9])};
            expected = {5'(values[10]), 5'(values[11]), 2'(values[12]), 1'(values[13]), 4'(values[14]),
                        1'(values[15]), 21'(values[16])};
            #1;
            if ({base_context, range_context, base_symbol, range_present, range_residual, golomb_present, golomb_value} !== expected)
                $fatal(1, "context size=%0d x=%0d y=%0d eob=%0d vectors=%0d got contexts %0d/%0d vs %0d/%0d",
                       SIZE, x, y, at_eob, rows, base_context, range_context, values[10], values[11]);
            rows++;
            count = $fscanf(fixture, "%d", values[0]);
        end
        if (rows < SIZE*SIZE*14) $fatal(1, "incomplete context coverage");
        $display("TEST_PASS context size=%0d vectors=%0d", SIZE, rows);
        $finish;
    end
endmodule
