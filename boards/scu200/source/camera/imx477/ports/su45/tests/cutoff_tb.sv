`timescale 1ns/1ps
module cutoff_tb;
    logic clk=0, reset, valid;
    logic [3:0] y;
    logic [127:0] pixels;
    logic [6:0] cutoff;
    block_cutoff dut (.*);
    integer input_file, cycles, expected;
    initial begin
        input_file=$fopen("cycles.txt","r");
        if (!input_file || !$value$plusargs("cycles=%d",cycles)) $fatal(1,"Missing vectors");
        for (integer i=0; i<cycles; i=i+1) begin
            if ($fscanf(input_file,"%d %d %d %h %d",reset,valid,y,pixels,expected)!=5)
                $fatal(1,"Short vector file");
            #2 clk=1;
            #2 clk=0;
            if (cutoff!==expected[6:0]) $fatal(1,"Cycle %0d expected %0d got %0d",i,expected,cutoff);
        end
        $display("PASS %0d clocks including stalled rows, resets and back-to-back blocks",cycles);
        $finish;
    end
endmodule
