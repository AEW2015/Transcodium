    localparam int FRAME = `FRAME_BYTES;
    localparam int REQUESTS = FRAME/128;
    int cycle = 0, issued = 0, completed = 0, received = 0, sent = 0;
    int peak = 0, misalign = 0;
    int due[2*REQUESTS+8], count[2*REQUESTS+8];
    logic [63:0] addr[2*REQUESTS+8];
    logic [7:0] tag[2*REQUESTS+8];
    logic corrupt = 0;
    logic held = 0, stalled = 0;
    logic [288:0] held_rx;
    logic [326:0] held_rq;
    function automatic [7:0] sample(input logic [63:0] a);
        return a[7:0] ^ a[15:8] ^ a[23:16] ^ {a[4:0],a[7:5]};
    endfunction
    always @(posedge clk) begin
        cycle <= cycle + 1;
        if (!reset && !requester_link_reset) begin
            if (held && (!rq_valid || held_rq !== {rq_data,rq_user,rq_keep,rq_last}))
                $fatal(1,"unstable RQ at cycle %d",cycle);
            if (stalled && !codec_reset && (!hevc_valid || held_rx !== {hevc_data,hevc_last}))
                $fatal(1,"unstable RX at cycle %d",cycle);
            if (rq_valid && rq_ready && rq_last && rq_user == 8'hff) begin
                int n;
                n = rq_data[74:64] * 4;
                if (issued-completed >= WINDOW || rq_data[103:96] >= WINDOW ||
                    rq_data[78:75] != 0 || rq_keep != 15 || rq_data[63:0] != SRC+misalign+sent ||
                    n == 0 || n%32 || rq_data[6:0]+n > 128 || rq_data[11:0]+n > 4096)
                    $fatal(1,"bad MRd %d, RQ %h, bytes %d",issued,rq_data,sent);
                due[issued] <= cycle + 250;
                addr[issued] <= rq_data[63:0];
                count[issued] <= n;
                tag[issued] <= rq_data[103:96];
                sent <= sent+n;
                issued <= issued+1;
                if (peak < issued+1-completed) peak <= issued+1-completed;
            end
            if (hevc_ready && hevc_valid) begin
                if (hevc_last !== (received%FRAME == FRAME-32) || hevc_data[287:256] !== 32'hffffffff)
                    $fatal(1,"bad keep/last at byte %d",received);
                for (int b=0; b<32; b++) if (hevc_data[8*b+:8] !== sample(SRC+misalign+received+b))
                    $fatal(1,"byte mismatch at %d",received+b);
                received <= received+32;
            end
        end
        held <= !reset && !requester_link_reset && rq_valid && !rq_ready;
        held_rq <= {rq_data,rq_user,rq_keep,rq_last};
        stalled <= !reset && !codec_reset && hevc_valid && !hevc_ready;
        held_rx <= {hevc_data,hevc_last};
    end
    always @(negedge clk) hevc_ready <= cycle%6 == 0;
    task automatic reply(input int idx);
        while (issued <= idx || cycle < due[idx]) tick();
        completion(idx);
        completed++;
    endtask
    task automatic clear_counters;
        issued=0;
        completed=0;
        received=0;
        sent=0;
        peak=0;
        misalign=0;
    endtask

    `include "duplex.svh"
    initial begin
        int t0, elapsed;
        repeat (3) tick();
        reset = 0;
        repeat (3) tick();
        mmio(0,0,32'h53435003);
        mmio(0,4,2);
        mmio(0,8,1);
        mmio(0,32,10240*32);
        mmio(0,40,32'h31323469);
        // Two in-order owners and out-of-order RC. The second source can
        // fill ahead of the first output. Hold off its replies across TX.
        submit(0,FRAME,96,DST);
        submit(1,FRAME,32,DST);
        t0 = cycle;
        rq_ready = 1;
        for (int i=0; i<REQUESTS; i+=2) begin
            reply(i+1);
            reply(i);
        end
        while (received < FRAME) tick();
        elapsed = cycle - t0;
        $display("WINDOW=%0d bytes=%0d cycles=%0d simulated %.1f MB/s at 125 MHz, 250-cycle latency",
                 WINDOW,FRAME,elapsed,125.0*FRAME/elapsed);
        if (peak != WINDOW || 125.0*FRAME/elapsed < 100) $fatal(1,"input window too slow");
        while (issued < REQUESTS+WINDOW) tick();
        rq_ready = 0;
        feed(0,32,0); write_rq(0,32);
        feed(32,7,1); write_rq(32,7);
        repeat (5) begin
            if (rq_valid) $fatal(1,"fence with pending reads");
            tick();
        end
        for (int i=0; i<WINDOW; i++) reply(REQUESTS+i);
        finish(32,7,0);
        reap(0,39,0);
        rq_ready = 1;
        for (int i=REQUESTS+WINDOW; i<2*REQUESTS; i++) reply(i);
        while (received < 2*FRAME) tick();
        rq_ready = 0;
        feed(0,32,0); write_rq(0,32);
        finish(0,32,0);
        feed(32,6,1); reap(1,32,4);
        if (posted != 3 || fences != 2 || sent != 2*FRAME) $fatal(1,"bad accounting");
        mmio(1,28,1); next_epoch();

        // Invalid descriptor, then legal 32-byte offset with short first
        // and final requests. A failed readback may never report success.
        clear_counters();
        submit(0,FRAME-32,32,DST);
        reap(0,0,1);
        misalign = 32;
        sent = FRAME;
        received = FRAME;
        submit(1,FRAME,32,DST);
        rq_ready = 1;
        for (int i=0; i<=REQUESTS; i++) reply(i);
        while (received < 2*FRAME) tick();
        rq_ready = 0;
        feed(0,32,1); write_rq(0,32);
        finish(0,32,1); reap(1,32,5);
        mmio(1,28,1); next_epoch();

        // Corrupt count, then drain the remaining legitimate tags.
        clear_counters();
        submit(0,FRAME,32,DST);
        rq_ready = 1;
        while (issued < WINDOW) tick();
        rq_ready = 0;
        corrupt=1;
        reply(0);
        corrupt=0;
        repeat (20) tick();
        if (dut.reset_ack || !dut.rx_fault || received) $fatal(1,"bad RC accepted or early reset");
        for (int i=1; i<WINDOW; i++) reply(i);
        next_epoch();

        // FLR must preserve an offered request across the stop, ignore a
        // foreign tag, then wait for the real terminal before ACK.
        clear_counters();
        submit(0,FRAME,32,DST);
        while (!rq_valid) tick();
        tick();
        recovery_request = 1;
        repeat (5) tick();
        rq_ready = 1;
        tick();
        rq_ready = 0;
        cpl(SRC,8'h55,0,4);
        repeat (16) tick();
        if (recovery_ack || !dut.rx_pending) $fatal(1,"foreign tag released read");
        reply(0);
        while (!recovery_ack) tick();
        recovery_request = 0;
        next_epoch();

        // Hard link reset invalidates all outstanding tags.
        clear_counters();
        submit(0,FRAME,32,DST);
        rq_ready = 1;
        while (issued < WINDOW) tick();
        rq_ready = 0;
        requester_link_reset = 1;
        repeat (3) tick();
        requester_link_reset = 0;
        next_epoch();
        if (FRAME == 8192) duplex();
        $display("PASS replay WINDOW=%0d queue, split/reordered RC, fence, overflow, reset and recovery",WINDOW);
        $finish;
    end
endmodule
