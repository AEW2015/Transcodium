`timescale 1ns/1ps
module policy_tb;
    reg clk=0, reset=1, key=0, transfer=0, last=0, changed=0;
    wire restart;
    reg valid=0;
    reg signed [17:0] column [0:15];
    wire moved;
    integer checks=0, pictures=0;
    always #1 clk=~clk;
    interval_policy scheduler(.*);
    motion_count count(.clk, .clear(reset), .valid, .column, .changed(moved));

    task automatic clear_state;
        reset=1;
        repeat(3) @(negedge clk);
        reset=0;
    endtask
    task automatic picture(input bit is_key, input integer length, input integer motion, input bit expected);
        integer k;
        key=is_key;
        changed=1;
        repeat(motion) @(negedge clk);
        changed=0;
        for (k=1; k<=length; k=k+1) begin
            if (k%11==0) begin
                transfer=0;
                repeat(3) @(negedge clk);
            end
            transfer=1;
            last=(k==length);
            if (last) begin
                #0.1;
                if (restart !== expected)
                    $fatal(1,"picture %d key %b length %d motion %d expected restart %b actual %b",
                           pictures,key,length,motion,expected,restart);
                checks=checks+1;
            end
            @(negedge clk);
        end
        last=0; transfer=0;
        pictures=pictures+1;
    endtask
    task automatic difference(input integer target);
        integer remain, x, y, delta;
        clear_state();
        remain=target;
        for (x=0; x<16; x=x+1) begin
            valid=1;
            for (y=0; y<16; y=y+1) begin
                delta=remain>255?255:(remain< -255?-255:remain);
                column[y]=delta*4;
                remain=remain-delta;
            end
            @(negedge clk);
            valid=0;
            repeat(x%3) @(negedge clk);
        end
        repeat(6) @(negedge clk);
        if (moved !== (target>=1536 || target<= -1536))
            $fatal(1,"residual total %d misclassified",target);
        checks=checks+1;
    endtask

    initial begin
        difference(0);
        difference(1535); difference(1536); difference(1537);
        difference(-1535); difference(-1536); difference(-1537);
        difference(65280); difference(-65280);
        clear_state();
        picture(1,1000,0,0);
        repeat(118) picture(0,550,408,0);
        picture(0,550,408,1);
        picture(1,1000,0,0);
        picture(0,551,0,0);
        repeat(27) picture(0,100,0,0);
        picture(0,100,0,1);
        picture(1,1000,0,0);
        repeat(28) picture(0,100,0,0);
        picture(0,100,409,1);
        picture(1,1000,0,0);
        repeat(31) picture(0,100,0,0);
        picture(0,100,8160,1);
        picture(1,80000,0,0);
        picture(0,32767,0,0);
        picture(0,32768,0,1);
        picture(1,1000,0,0);
        picture(0,32769,0,1);
        $display("PASS checks=%0d pictures=%0d",checks,pictures);
        $finish;
    end
endmodule
