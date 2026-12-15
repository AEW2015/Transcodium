    integer expected_tail;
    localparam logic [63:0] SECOND = 64'h00000008100001a0;
    task automatic pre_read(input bit bad);
        begin
            read_rq(SRC+4096,0);
            if (tokens != (bad ? 3 : 1)) $fatal(1,"premature second token");
            // The first output becomes valid while the second MRd is in flight.
            av1_valid = 1;
            av1_data = {4'd1,56'd0,pixel(0)};
            repeat (4) begin
                if (av1_ready || hevc_valid) $fatal(1,"accepted output before prefetch returned");
                tick();
            end
            cpl(SRC+4096,0,bad ? 32'hdeadbeef : REQUEST,4);
            if (!bad) begin
                repeat (3) begin
                    if (!hevc_valid || !hevc_last || av1_ready) $fatal(1,"second token lost");
                    tick();
                end
                hevc_ready = 1;
                tick();
                hevc_ready = 0;
            end
            if (hevc_valid || !av1_ready) $fatal(1,"failed to resume active descriptor");
            tick();
            av1_valid = 0;
            feed(1,31,0);
            write_rq(0,32);
            feed(32,7,1);
            write_rq(32,7);
            finish(32,7,0);
        end
    endtask
    task automatic second_job;
        reg [255:0] bytes, data;
        begin
            // Single wide beat with a different destination and host capacity.
            bytes = line(9,8);
            av1_data = {4'd8,bytes[63:0]};
            av1_valid = 1;
            av1_last = 1;
            while (!av1_ready) begin
                if (hevc_valid || rq_valid) $fatal(1,"duplicate command or token");
                tick();
            end
            tick();
            av1_valid = 0;
            av1_last = 0;
            data = {bytes[127:0],64'h808,SECOND};
            accept_rq(data,255,255,0);
            accept_rq(0,0,15,1);
            read_rq(SECOND,31);
            cpl(SECOND,31,bytes[31:0],4);
        end
    endtask
    initial begin
        repeat (5) tick(); reset = 0;
        submit(0,4,64,DST);
        submit(1,4,32,SECOND);
        launch();
        pre_read(0);
        expected_tail = 1;
        reap(0,39,0);
        second_job();
        expected_tail = 2;
        reap(1,8,0);
        if (tokens != 2 || posted != 3 || fences != 2) $fatal(1,"good prefetch accounting");
        submit(2,4,64,DST);
        submit(3,4,32,SECOND);
        launch();
        pre_read(1);
        expected_tail = 4;
        repeat (12) tick();
        reap(2,39,0);
        reap(3,0,2);
        if (tokens != 3 || posted != 5 || fences != 3) $fatal(1,"bad prefetch accounting");

        // A reset cancels the prefetched token and reuses slot zero.
        submit(4,4,64,DST);
        submit(5,4,32,SECOND);
        launch();
        read_rq(SRC+4096,0);
        cpl(SRC+4096,0,REQUEST,4);
        hevc_ready = 1; tick(); hevc_ready = 0;
        if (tokens != 5) $fatal(1,"missing queued token");
        mmio(1,28,1);
        next_epoch();
        submit(0,4,32,DST);
        launch();
        feed(0,1,1); write_rq(0,1); finish(0,1,0);
        expected_tail = 1;
        reap(0,1,0);
        if (tokens != 6 || posted != 6 || fences != 4) $fatal(1,"prefetch reset accounting");
        $display("PASS second cam3 request prefetched, first output stalled, distinct slots, failing second command, epoch reset");

        // The final eight-byte transfer straddles the host limit. Only
        // the first byte belongs to the allocated line.
        submit(1,4,32,DST);
        read_rq(SRC+4096,0);
        cpl(SRC+4096,0,REQUEST,4);
        hevc_ready = 1; tick(); hevc_ready = 0;
        feed(0,31,0);
        av1_data = line(31,8);
        av1_data[67:64] = 8;
        av1_valid = 1;
        av1_last = 1;
        while (!av1_ready) tick();
        tick();
        av1_valid = 0;
        av1_last = 0;
        write_rq(0,32);
        finish(0,32,0);
        expected_tail = 2;
        reap(1,32,4);

        // A malformed width fails the epoch after fencing a prior write.
        submit(2,4,64,DST);
        launch();
        feed(0,32,0);
        write_rq(0,32);
        av1_data = {4'd7,64'd0};
        av1_valid = 1;
        while (!av1_ready) tick();
        tick();
        av1_valid = 0;
        finish(0,32,0);
        next_epoch();
        if (tokens != 8 || posted != 8 || fences != 6) $fatal(1,"fault accounting");
        $display("PASS wide beat crossing capacity and malformed transfer after posted data");
        $finish;
    end
endmodule
