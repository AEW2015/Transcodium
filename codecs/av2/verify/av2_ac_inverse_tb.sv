`timescale 1ns/1ps
module av2_ac_inverse_tb;
    logic clk=0, reset, start, done;
    logic [7:0] pred;
    logic [10:0] dc;
    logic [279:0] ac;
    logic [11:0] bottom_sum, right_sum, expect_bottom, expect_right;
    av2_ac_inverse dut(.*);
    always #1 clk = !clk;

    string vectors;
    integer f, count, cycles;
    initial begin
        if (!$value$plusargs("vectors=%s", vectors)) $fatal(1, "Supply +vectors=file");
        f = $fopen(vectors,"r");
        if (f==0) $fatal(1, "Open failed");
        reset=1;
        start=0;
        repeat(2) @(negedge clk);
        reset=0;
        count=0;
        while ($fscanf(f,"%h %h %h %h %h",pred,dc,ac,expect_bottom,expect_right)==5) begin
            if (count%751 == 0) begin
                // Discard a partial transform before the real input.
                start=1;
                @(negedge clk);
                start=0;
                repeat(23) @(negedge clk);
                reset=1;
                @(negedge clk);
                reset=0;
            end
            start=1;
            @(negedge clk);
            pred=~pred;
            dc=~dc;
            ac=~ac;
            start=0;
            cycles=0;
            while (!done && cycles < 160) begin
                @(negedge clk);
                cycles=cycles+1;
            end
            if (cycles!=143 || done!==1'b1 || bottom_sum!==expect_bottom || right_sum!==expect_right)
                $fatal(1, "vector %0d cycle %0d bottom %0d/%0d right %0d/%0d",
                       count,cycles,bottom_sum,expect_bottom,right_sum,expect_right);
            count=count+1;
        end
        @(negedge clk);
        if (done || count==0) $fatal(1, "Pulse width or vector count");
        $display("AV2_AC_RTL_PASS blocks=%0d cycles=%0d",count,cycles);
        $finish;
    end
endmodule
