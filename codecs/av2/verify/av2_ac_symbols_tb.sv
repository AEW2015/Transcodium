`timescale 1ns/1ps
module av2_ac_symbols_tb #(parameter integer N = 36, parameter bit MOTION = 0);
    logic clk = 0, reset = 1, start = 0, key, ready = 0;
    logic [10:0] dc;
    logic [(N-1)*8-1:0] ac;
    logic [14:0] sign_cdf;
    wire valid, last, literal;
    wire [3:0] symbol;
    wire [4:0] nsym;
    wire [14:0] prev, cur;
    wire [6:0] context_id;
    av2_ac_symbols #(.N(N), .MOTION(MOTION)) dut(.*);
    always #5 clk = ~clk;

    integer fd, n, i, blocks = 0, total = 0, ticks = 0;
    integer expected_symbol, count, edge_a, edge_b;
    logic [31:0] rng = 32'h47544132;
    logic [40:0] held;
    logic stalled = 0;
    string path;
    initial begin
        if (!$value$plusargs("input=%s",path)) $fatal(1,"missing input");
        fd = $fopen(path,"r");
        if (!fd) $fatal(1,"open failed");
        repeat (2) @(negedge clk);
        reset = 0;
        while ($fscanf(fd,"%d %d %h %h %d\n",key,sign_cdf,dc,ac,n)==5) begin
            start = 1;
            ready = 0;
            @(negedge clk);
            start = 0;
            if (blocks == 0) begin
                // Reset with a valid token waiting for acceptance.
                repeat (7) @(negedge clk);
                if (!valid) $fatal(1,"expected stalled EOB");
                reset = 1;
                @(negedge clk);
                if (valid) $fatal(1,"reset did not discard token");
                reset = 0;
                start = 1;
                @(negedge clk);
                start = 0;
            end
            i = 0;
            while (i < n) begin
                rng = {rng[30:0],rng[31]^rng[21]^rng[1]^rng[0]};
                ready = blocks[0] || (rng[0] && rng[2]);
                if (stalled && (!valid || held !== {last,literal,symbol,nsym,prev,cur}))
                    $fatal(1,"unstable stalled token");
                stalled = valid && !ready;
                held = {last,literal,symbol,nsym,prev,cur};
                if (valid && ready) begin
                    if ($fscanf(fd,"%d %d %d %d\n",expected_symbol,count,edge_a,edge_b)!=4)
                        $fatal(1,"missing expected token");
                    if (last !== (i == n-1) || literal !== (count == 0) ||
                        symbol !== expected_symbol[3:0] || nsym !== (count ? count[4:0] : 5'd2) ||
                        (count && (prev !== edge_a[14:0] || cur !== edge_b[14:0])))
                        $fatal(1,"block %0d token %0d got %d %d %d %d bypass %d last %d expected %d %d %d %d",
                            blocks,i,symbol,nsym,prev,cur,literal,last,expected_symbol,count,edge_a,edge_b);
                    i = i + 1;
                end
                ticks = ticks + 1;
                if (ticks > 10000000) $fatal(1,"timeout");
                @(negedge clk);
            end
            if (valid) $fatal(1,"unexpected trailing token");
            total = total+n;
            blocks = blocks+1;
        end
        $display("AC_SYMBOLS_OK %d %d %d",blocks,total,ticks);
        $finish;
    end
endmodule
