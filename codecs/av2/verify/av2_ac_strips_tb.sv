`timescale 1ns/1ps
module av2_ac_strips_tb #(parameter int N=36);
    bit clk, reset = 1, pixel_valid, block_ready;
    bit [1:0] pixel_plane;
    bit [10:0] pixel_x, pixel_y;
    bit [31:0] pixel_data;
    wire pixel_ready, invalid, complete, block_valid;
    wire [23:0] means;
    wire [15:0] ysum;
    wire [(N-1)*8-1:0] ac;
    localparam int WIDTH = (N-1)*8+40;
    av2_ac_strips #(.N(N)) dut (.*);
    always #2.666 clk = ~clk;

    logic [7:0] raw [0:3133439];
    logic [WIDTH-1:0] expected [0:8159];
    logic [WIDTH-1:0] saved;
    bit active, stalled;
    int cycles, words, blocks, first, blocked, interval, previous;
    bit [31:0] rnd = 32'hd5c2f901;
    always @(negedge clk) begin
        rnd <= {rnd[30:0],rnd[31] ^ rnd[21] ^ rnd[1] ^ rnd[0]};
        // Stall for several bands at first, then vary output readiness.
        block_ready <= cycles >= 110000 && (cycles < 175000 || (rnd[3] && rnd[9]));
    end

    always @(posedge clk) if (active) begin : check
        int sb, sub, bx, by;
        cycles++;
        if (cycles > 2400000) $fatal(1, "frame timeout");
        if (invalid || complete !== (words == 783360)) $fatal(1, "input at word %d", words);
        if (pixel_valid && !pixel_ready) blocked++;
        if (pixel_valid && pixel_ready) words++;
        if (stalled && (!block_valid || saved !== {ac,ysum,means})) $fatal(1, "unstable");
        stalled = block_valid && !block_ready;
        saved = {ac,ysum,means};
        if (block_valid && first == 0) first = cycles;
        if (block_valid && block_ready) begin
            sb = blocks/16;
            sub = blocks%16;
            bx = (sb%30)*4 + (sub/4%2)*2 + sub%2;
            by = (sb/30)*4 + (sub/8)*2 + sub/2%2;
            if (blocks >= 8160 || expected[by*120+bx] !== saved)
                $fatal(1, "block %0d xy=%0d,%0d expected=%h actual=%h",
                       blocks,bx,by,expected[by*120+bx],saved);
            if (blocks >= 2 && cycles < 175000 && (interval == 0 || cycles-previous < interval))
                interval = cycles-previous;
            previous = cycles;
            blocks++;
        end
    end

    task automatic send(input int p, x, y, input bit bad);
        integer offset;
        begin
            pixel_valid = 1;
            pixel_plane = p[1:0];
            pixel_x = x[10:0];
            pixel_y = y[10:0];
            offset = (p == 0) ? y*1920+x : 2088960+(p%2 == 0 ? 522240 : 0)+y*960+x;
            for (int i=0; i<4; i++) pixel_data[i*8+:8] = raw[offset+i];
            do @(posedge clk); while (!pixel_ready);
            if (invalid !== bad) $fatal(1, "input check plane=%0d x=%0d y=%0d",p,x,y);
            @(negedge clk);
            pixel_valid = 0;
            if (rnd[3:0] == 0) @(negedge clk);
        end
    endtask

    task automatic lines(input int height);
        for (int y=0;y<height;y++)
            for (int x=0;x<1920;x+=8) begin
                send(0,x,y,0);
                send(0,x+4,y,0);
                if (y%2==1) begin
                    send(1,x/2,y/2,0);
                    send(2,x/2,y/2,0);
                end
            end
    endtask

    initial begin
        int fd;
        fd = $fopen("raw.i420","rb");
        if ($fread(raw,fd) != 3133440) $fatal(1, "raw frame");
        $fclose(fd);
        $readmemh("expected.hex",expected);
        repeat(3) @(negedge clk);
        reset = 0;
        send(3,0,0,1);
        send(1,4,0,1);
        send(2,0,1,1);
        lines(16);
        send(0,0,0,1);
        // Reset with the first block stalled and another transform active.
        repeat(190) @(negedge clk);
        if (!block_valid) $fatal(1, "expected stalled block");
        reset = 1;
        repeat(2) @(negedge clk);
        if (pixel_ready || block_valid || complete) $fatal(1, "reset");
        reset = 0;
        active = 1;
        lines(1080);
        for (int p=0;p<3;p++)
            for (int y=(p==0?1080:540);y<(p==0?1088:544);y++)
                for (int x=0;x<(p==0?1920:960);x+=4) send(p,x,y,0);
        while (blocks < 8160) @(negedge clk);
        repeat(8) @(negedge clk);
        if (!complete || block_valid || blocked == 0 || first == 0 || first > 14000)
            $fatal(1, "drain check");
        active = 0;
        send(0,0,0,1);
        $display("AV2_AC_STRIPS_PASS n=%0d words=%0d blocks=%0d stalls=%0d first=%0d cycles=%0d interval=%0d",
                 N,words,blocks,blocked,first,cycles,interval);
        $finish;
    end
endmodule
