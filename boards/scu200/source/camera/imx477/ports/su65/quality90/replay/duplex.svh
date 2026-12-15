    // One full MRd tail and another tag's header share a physical beat.
    task automatic cross_tags(input int a, input int b);
        logic [2303:0] beats;
        while (issued <= a || issued <= b || cycle < due[a] || cycle < due[b]) tick();
        if (count[a] != 128 || count[b] != 128 || tag[a] == tag[b])
            $fatal(1,"cross_tags requires two full outstanding reads");
        beats = 0;
        for (int i=0; i<2; i++) begin
            int base, req;
            base = i*144*8;
            req = i == 0 ? a : b;
            beats[base+:12] = addr[req][11:0];
            beats[base+16+:13] = 128;
            beats[base+30] = 1;
            beats[base+32+:11] = 32;
            beats[base+64+:8] = tag[req];
            for (int j=0; j<128; j++) beats[base+96+8*j+:8] = sample(addr[req]+j);
        end
        for (int k=0; k<9; k++) begin
            rc_valid = 1;
            rc_data = beats[k*256+:256];
            rc_user = 0;
            rc_user[32] = k == 0 || k == 4;
            rc_user[34] = k == 4 || k == 8;
            rc_user[37:35] = k == 4 ? 2 : 6;
            rc_user[31:0] = k == 0 ? 32'hfffff000 : k == 4 ? 32'hf0000fff :
                             k == 8 ? 32'h0fffffff : 32'hffffffff;
            tick();
        end
        rc_valid = 0;
        completed += 2;
    endtask

    // Exercise a full tile's worth of 32-byte MWr packets while reading
    // ahead. Backpressure both RQ beat types. The BAR completion cannot
    // precede the real fence and the second CQ owner remains independent.
    task automatic duplex;
        int bytes;
        logic tail;
        logic [255:0] expected, packet;
        clear_counters();
        submit(0,FRAME,196608,DST);
        submit(1,FRAME,32,DST);
        rq_ready = 1;
        for (int i=0; i<REQUESTS; i++) reply(i);
        while (received < FRAME) tick();
        bytes=0;
        tail=0;
        fork
            begin
                feed(0,196608,1);
            end
            begin
                for (int i=REQUESTS; i<2*REQUESTS; i+=2) cross_tags(i+1,i);
                while (received < 2*FRAME) tick();
            end
            begin
                while (bytes < 196608) begin
                    rq_ready = cycle%13 >= 3;
                    @(posedge clk);
                    if (rq_valid && rq_ready) begin
                        if (tail) begin
                            if ({rq_data,rq_user,rq_keep,rq_last} !==
                                {128'd0,expected[255:128],62'd0,8'h0f,1'b1})
                                $fatal(1,"lost tail at %d",bytes);
                            bytes += 32;
                            tail = 0;
                        end else if (!rq_last) begin
                            expected = line(bytes,32);
                            packet = 0;
                            packet[255:128] = expected[127:0];
                            packet[63:0] = DST+bytes;
                            packet[75] = 1;
                            packet[74:64] = 8;
                            if ({rq_data,rq_user,rq_keep} !== {packet,62'hff,8'hff})
                                $fatal(1,"bad header at %d",bytes);
                            tail=1;
                        end else if (rq_user != 8'hff) $fatal(1,"early fence");
                    end
                    tick();
                end
                rq_ready = 0;
            end
        join
        finish(196608-32,32,0);
        reap(0,196608,0);
        feed(0,32,0); write_rq(0,32);
        mmio(1,28,1);
        finish(0,32,0);
        next_epoch();
        $display("PASS replay WINDOW=%0d concurrent posted writes, cross-tag straddle, 192 KiB and soft-reset fence",WINDOW);
    endtask
