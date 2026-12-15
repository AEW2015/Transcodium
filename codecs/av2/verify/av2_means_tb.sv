`timescale 1ns/1ps
module av2_means_tb;
    bit clk, reset = 1, pixel_valid, block_ready;
    bit [1:0] pixel_plane;
    bit [10:0] pixel_x, pixel_y;
    bit [31:0] pixel_data;
    wire pixel_ready, invalid, complete, block_valid;
    wire [23:0] means;
    av2_means dut (.*);
    always #2.666 clk = ~clk;

    int count, cycles, backpressure, first, words;
    bit prev_stall;
    logic [23:0] saved;
    bit [31:0] rnd = 32'h84250236;
    bit active;
    always @(negedge clk) begin
        rnd <= {rnd[30:0],rnd[31] ^ rnd[21] ^ rnd[1] ^ rnd[0]};
        // Hold off for more than eight bands, then vary readiness.
        block_ready <= cycles >= 110000 && rnd[3] && rnd[9];
    end

    function automatic logic [7:0] sample(input integer p, x, y);
        if (y >= (p == 0 ? 1080 : 540)) return 128;
        if (x < 16) return 255;
        if (x >= (p == 0 ? 1904 : 952)) return 0;
        return 8'((x * 137 + y * 61 + p * 19 + x*y) ^ (y >> 1));
    endfunction

    function automatic logic [7:0] oracle(input int p, bx, by);
        integer sum, side;
        side = p == 0 ? 16 : 8;
        sum = side*side/2;
        for (int y = 0; y < side; y++)
            for (int x = 0; x < side; x++)
                sum += int'(sample(p,bx*side+x,by*side+y));
        return 8'(sum/(side*side));
    endfunction

    always @(posedge clk) if (active) begin : score
        integer sb, sub, bx, by;
        logic [23:0] want;
        cycles++;
        if (cycles > 1500000) $fatal(1, "did not drain");
        if (invalid) $fatal(1, "unexpected input error");
        if (complete !== (words == 783360))
            $fatal(1, "incorrect complete at word %0d", words);
        if (pixel_valid && !pixel_ready) backpressure++;
        if (pixel_valid && pixel_ready) words++;
        if (prev_stall && (!block_valid || means !== saved))
            $fatal(1, "unstable output at block %0d", count);
        prev_stall = block_valid && !block_ready;
        saved = means;
        if (block_valid && first == 0) first = cycles;
        if (block_valid && block_ready) begin
            sb = count/16;
            sub = count%16;
            bx = (sb%30)*4 + (sub/4%2)*2 + sub%2;
            by = (sb/30)*4 + (sub/8)*2 + sub/2%2;
            want = {oracle(2,bx,by),oracle(1,bx,by),oracle(0,bx,by)};
            if (count >= 8160 || want !== means)
                $fatal(1, "block %0d xy=%0d,%0d expected=%h actual=%h",
                       count,bx,by,want,means);
            count++;
        end
    end

    task automatic send(input int p, x, y, input bit expect_bad);
        begin
            pixel_valid = 1;
            pixel_plane = p[1:0];
            pixel_x = x[10:0];
            pixel_y = y[10:0];
            for (int i=0;i<4;i++) pixel_data[i*8+:8] = sample(p,x+i,y);
            do @(posedge clk); while (!pixel_ready);
            if (invalid !== expect_bad) $fatal(1, "bad invalid on p=%0d x=%0d y=%0d",p,x,y);
            @(negedge clk);
            pixel_valid = 0;
            if (rnd[3:0] == 0) @(negedge clk);
        end
    endtask

    initial begin
        repeat(3) @(negedge clk);
        reset = 0;
        send(3,0,0,1);
        send(1,4,0,1);
        send(2,0,1,1);
        for (int x=0;x<1920;x+=4) send(0,x,0,0);
        send(0,0,0,1);
        reset = 1;
        repeat(2) @(negedge clk);
        if (pixel_ready || block_valid || complete) $fatal(1, "reset");
        reset = 0;
        active = 1;
        // Same word order as imx477_av1_source, including the planar pad.
        for (int y=0;y<1080;y++)
            for (int x=0;x<1920;x+=8) begin
                send(0,x,y,0);
                send(0,x+4,y,0);
                if (y%2==1) begin
                    send(1,x/2,y/2,0);
                    send(2,x/2,y/2,0);
                end
            end
        for (int p=0;p<3;p++)
            for (int y=(p==0?1080:540);y<(p==0?1088:544);y++)
                for (int x=0;x<(p==0?1920:960);x+=4) send(p,x,y,0);
        while (count < 8160) @(negedge clk);
        repeat(8) @(negedge clk);
        if (!complete || block_valid || backpressure == 0 || first == 0 || first > 14000)
            $fatal(1, "drain check c=%0d v=%0d stalls=%0d first=%0d",complete,block_valid,backpressure,first);
        active = 0;
        send(0,0,0,1);
        $display("AV2_MEANS_PASS words=%0d blocks=%0d stalls=%0d first=%0d cycles=%0d",
                 words,count,backpressure,first,cycles);
        $finish;
    end
endmodule
