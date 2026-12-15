`timescale 1ns/1ps
module av2_predict_tb;
    bit clk, reset=1, key, block_valid, levels_ready;
    bit [23:0] means;
    wire block_ready, levels_valid, changed;
    wire [32:0] levels;
    av2_predict dut (.*);
    always #2.666 clk = ~clk;

    logic [33:0] expected [0:8159];
    logic [23:0] anchor [0:8159];
    logic [33:0] held;
    bit stalled, pending;
    int sent, received, cycles, total, frame;
    bit [31:0] seed = 32'h34895721;

    always @(posedge clk) begin : scoreboard
        integer x, y, j, sub, diff, mag, pred;
        logic [33:0] want;
        cycles++;
        if (cycles > 120000) $fatal(1,"timeout");
        if (reset) begin
            sent=0;
            received=0;
            stalled=0;
            pending=0;
        end else begin
            pending = block_valid && !block_ready;
            if (block_valid && block_ready) begin
                if (sent >= 8160) $fatal(1, "too many input blocks");
                sub = sent%16;
                x = ((sent/16)%30)*4 + (sub/4%2)*2 + sub%2;
                y = (sent/480)*4 + (sub/8)*2 + sub/2%2;
                j = y*120+x;
                want = 0;
                for (int p=0;p<3;p++) begin
                    if (!key) pred = int'(anchor[j][8*p+:8]);
                    else if (x>0 && y>0)
                        pred = (int'(anchor[j-1][8*p+:8]) + int'(anchor[j-120][8*p+:8]) + 1)/2;
                    else if (x>0) pred = int'(anchor[j-1][8*p+:8]);
                    else if (y>0) pred = int'(anchor[j-120][8*p+:8]);
                    else pred = 128;
                    diff = int'(means[8*p+:8]) - pred;
                    mag = diff<0 ? -diff : diff;
                    if (p==0) want[33] = mag>=6;
                    mag = !key && mag<=2 ? 0 : (mag*(p==0?128:64)+24)/49;
                    want[p*11+:11] = 11'(diff<0 ? -mag : mag);
                end
                if (key) anchor[j] = means;
                expected[sent] = want;
                sent++;
            end
            if (stalled && (!levels_valid || {changed,levels} !== held))
                $fatal(1,"output changed under backpressure");
            stalled = levels_valid && !levels_ready;
            held = {changed,levels};
            if (levels_valid && levels_ready) begin
                if (received>=sent || held !== expected[received])
                    $fatal(1,"frame=%0d block=%0d got=%h want=%h",
                           frame,received,held,expected[received]);
                received++;
                total++;
            end
        end
    end

    initial begin
        repeat(2) @(negedge clk);
        for (frame=0;frame<6;frame++) begin
            reset=0;
            key = frame==0 || frame==3 || frame==4;
            while (received<8160 && !(frame==3 && sent==63)) begin
                seed = {seed[30:0], seed[31]^seed[21]^seed[1]^seed[0]};
                block_valid = pending ||
                              (sent<8160 && (frame==0 || seed[14] || !seed[2]));
                levels_ready = frame==0 || seed[0] || seed[5];
                means = frame==2 ? 0 : (24'(sent * 154859) ^ (24'had1821 * 24'(frame)));
                @(negedge clk);
            end
            reset=1;
            block_valid=0;
            repeat(2) @(negedge clk);
            if (levels_valid || block_ready) $fatal(1,"reset did not clear");
        end
        $display("AV2_PREDICT_PASS levels=%0d cycles=%0d",total,cycles);
        $finish;
    end
endmodule
