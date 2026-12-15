`timescale 1ns/1ps
// Exercise the external PCIe pins, including all SQ and CQ accesses. The
// codec is represented by the two ready/valid ports on the PCIe side of CDC.
module cam3_dma_tb #(parameter int LINES = 131072);
    localparam logic [31:0] REQUEST = 32'h336d6163;
    localparam logic [63:0] SRC = 64'h0000000300000080;
    localparam logic [63:0] DST = 64'h00000004ffffffc0;
    localparam logic [63:0] PTS = 64'h0123456701234567;
    localparam logic [31:0] TAG = 32'h87654321;
    logic clk = 0, reset = 1;
    always #4 clk = !clk;
    logic recovery_request = 0, requester_link_reset = 0;
    logic codec_link_ready = 1, codec_error = 0;
    wire codec_reset, recovery_ack;
    logic [255:0] cq_data = 0, rc_data = 0;
    logic [87:0] cq_user = 0;
    logic [42:0] rc_user = 0;
    logic [7:0] cq_keep = 0;
    logic cq_valid = 0, rc_valid = 0, rq_ready = 0;
    wire [255:0] cc_data, rq_data;
    wire [61:0] rq_user;
    wire [7:0] rq_keep, cc_keep;
    wire cq_ready, cc_valid, cc_last, rq_valid, rq_last;
    wire hevc_valid, hevc_last, av1_ready, arvalid, awvalid, wvalid;
    wire [287:0] hevc_data;
    logic hevc_ready = 0, av1_valid = 0, av1_last = 0;
    logic [7:0] av1_data = 0;
    logic [31:0] epoch = 0;
    integer flushes = 0, tokens = 0, posted = 0, fences = 0;
    integer offline = 0;
    pcie_queued_codec_transport #(
        .CAPACITY_BEATS(LINES), .INPUT_CAPACITY_BEATS(LINES),
        .INPUT_WIDTH(288), .INPUT_FOURCC(REQUEST)
    ) dut (
        .clk, .reset, .bme(1'b1), .memory_ready(1'b1),
        .recovery_request, .requester_link_reset, .recovery_ack,
        .cq_data, .cq_user, .cq_keep, .cq_valid, .cq_last(1'b1), .cq_ready,
        .cc_data, .cc_keep, .cc_valid, .cc_last, .cc_ready(1'b1),
        .rq_data, .rq_user, .rq_keep, .rq_valid, .rq_last, .rq_ready,
        .rc_data, .rc_user, .rc_valid, .codec_reset, .codec_link_ready, .codec_error,
        .codec_needs_independent(1'b0), .hevc_valid, .hevc_ready, .hevc_last, .hevc_data,
        .av1_valid, .av1_ready, .av1_last, .av1_keyframe(1'b1), .av1_data,
        .codec_fence_ready(1'b1), .arvalid, .awvalid, .wvalid
    );

    always @(posedge clk) begin
        if (arvalid || awvalid || wvalid) $fatal(1,"Packet DDR request");
        if (codec_reset) begin
            flushes <= flushes + 1;
            offline <= 5;
            codec_link_ready <= 0;
        end else if (offline != 0) begin
            offline <= offline - 1;
            codec_link_ready <= offline == 1;
        end
        if (hevc_valid && hevc_ready) tokens <= tokens+1;
        if (rq_valid && rq_ready && !rq_last) posted <= posted+1;
        if (rq_valid && rq_ready && rq_last && rq_user[7:0] == 8'h0f &&
            rq_data[103:96] == 8'h1f) fences <= fences + 1;
    end
    initial begin
        #2000000;
        $fatal(1,"timeout phase=%d recovery=%d",dut.phase,dut.recovery);
    end
    task automatic tick;
        @(negedge clk);
    endtask
    task automatic mmio(input bit wr, input [11:0] offset, input [31:0] data);
        while (!cq_ready) tick();
        cq_user = 0;
        cq_user[40] = 1;
        cq_user[3:0] = 15;
        cq_data = 0;
        cq_data[11:0] = offset;
        cq_data[74:64] = 1;
        cq_data[75] = wr;
        cq_data[103:96] = 8'h57;
        cq_data[159:128] = data;
        cq_keep = wr ? 8'h1f : 8'h0f;
        cq_valid = 1;
        tick();
        cq_valid = 0;
        if (!wr) begin
            while (!cc_valid) tick();
            if (!cc_last || cc_keep != 15 || cc_data[71:64] !== 8'h57 || cc_data[127:96] !== data)
                $fatal(1,"BAR offset %h expected %h got %h",offset,data,cc_data[127:96]);
        end
        tick();
    endtask
    task automatic submit(input integer seq, input [31:0] len, input [31:0] capacity,
                          input [63:0] dest);
        integer base;
        begin
            base = 64 + 64*(seq & 1);
            mmio(1,base,seq);
            mmio(1,base+4,epoch);
            mmio(1,base+8,TAG+seq);
            mmio(1,base+12,len);
            mmio(1,base+16,capacity);
            mmio(1,base+20,SRC[31:0]);
            mmio(1,base+24,SRC[63:32]);
            mmio(1,base+28,dest[31:0]);
            mmio(1,base+32,dest[63:32]);
            mmio(1,base+36,PTS[31:0]+seq);
            mmio(1,base+40,PTS[63:32]);
            mmio(1,base+44,0);
            mmio(1,16,seq+1);
        end
    endtask
    task automatic reap(input integer seq, input [31:0] transferred, input [7:0] status);
        integer base;
        begin
            repeat (6) tick();
            base = 256 + 64*(seq & 1);
            mmio(0,20,seq+1);
            mmio(0,base,seq);
            mmio(0,base+4,epoch);
            mmio(0,base+8,TAG+seq);
            mmio(0,base+12,transferred != 0);
            mmio(0,base+16,status == 0 ? transferred : 0);
            mmio(0,base+20,status);
            mmio(0,base+24,PTS[31:0]+seq);
            mmio(0,base+28,PTS[63:32]);
            mmio(0,base+40,transferred);
            mmio(1,24,seq+1);
            mmio(0,24,seq+1);
        end
    endtask
    task automatic accept_rq(input [255:0] data, input [7:0] user, input [7:0] keep,
                             input bit last);
        begin
            while (!rq_valid) tick();
            repeat (3) begin
                if ({rq_valid,rq_data,rq_user,rq_keep,rq_last} !== {1'b1,data,54'd0,user,keep,last})
                    $fatal(1,"RQ expected %h %h %h %d got %h %h %h %d",data,user,keep,last,
                           rq_data,rq_user,rq_keep,rq_last);
                tick();
            end
            rq_ready = 1;
            tick();
            rq_ready = 0;
        end
    endtask
    task automatic read_rq(input [63:0] address, input [7:0] tag);
        reg [255:0] data;
        begin
            data = 0;
            data[63:0] = address;
            data[74:64] = 1;
            data[103:96] = tag;
            accept_rq(data,15,15,1);
        end
    endtask
    task automatic cpl(input [63:0] address, input [7:0] tag, input [31:0] data,
                       input [12:0] bytes);
        begin
            rc_data = 0;
            rc_data[11:0] = address[11:0];
            rc_data[28:16] = bytes;
            rc_data[30] = 1;
            rc_data[42:32] = 1;
            rc_data[71:64] = tag;
            rc_data[127:96] = data;
            rc_user = 0;
            rc_user[31:0] = 32'hf000;
            rc_user[32] = 1;
            rc_user[34] = 1;
            rc_user[37:35] = 3;
            rc_valid = 1;
            tick();
            rc_valid = 0;
        end
    endtask
    task automatic launch;
        begin
            read_rq(SRC,0);
            cpl(SRC,0,REQUEST,4);
            repeat (2) begin
                if (!hevc_valid || !hevc_last || hevc_data !== {32'd15,224'd0,REQUEST})
                    $fatal(1,"missing cam3 token");
                tick();
            end
            hevc_ready = 1;
            tick();
            hevc_ready = 0;
        end
    endtask
    function automatic [7:0] pixel(input integer i);
        pixel = (i * 27) + 5;
    endfunction
    function automatic [255:0] line(input integer base, input integer len);
        line = 0;
        for (integer i=0; i<len; i++) line[i*8+:8] = pixel(base+i);
    endfunction
    task automatic feed(input integer base, input integer len, input bit last);
        begin
            for (integer i=0; i<len; i++) begin
                if (i == 3) tick();
                av1_valid = 1;
                av1_data = pixel(base+i);
                av1_last = last && i == len-1;
                while (!av1_ready) tick();
                tick();
                av1_valid = 0;
            end
            av1_last = 0;
        end
    endtask
    task automatic write_rq(input integer base, input integer len);
        reg [255:0] data, bytes;
        begin
            data = 0;
            bytes = line(base,len);
            data[63:0] = DST + base;
            data[74:64] = 8;
            data[75] = 1;
            data[255:128] = bytes[127:0];
            accept_rq(data,255,255,0);
            accept_rq({128'd0,bytes[255:128]},0,15,1);
        end
    endtask
    task automatic finish(input integer base, input integer len, input bit bad);
        reg [255:0] bytes;
        begin
            bytes = line(base,len);
            read_rq(DST+base,31);
            cpl(DST+base,31,bytes[31:0]^bad,4);
        end
    endtask
    task automatic next_epoch;
        begin
            repeat (16) tick();
            epoch = epoch+1;
            mmio(0,8,5);
            mmio(0,12,epoch);
            mmio(0,16,0);
            mmio(0,20,0);
            mmio(0,24,0);
            if (flushes != epoch) $fatal(1,"duplicate or missing codec flush");
        end
    endtask
    initial begin
        repeat (3) tick();
        reset = 0;
        repeat (3) tick();
        mmio(0,0,32'h53435003);
        mmio(0,4,2);
        mmio(0,8,1);
        mmio(0,32,LINES*32);
        mmio(0,36,0);
        mmio(0,40,REQUEST);
        // Reduce the device limit to exercise missing terminal bytes at
        // the same counter boundary as a full 4 MiB camera result.
        if (LINES == 2) begin
            submit(0,4,64,DST);
            launch();
            feed(0,32,0); write_rq(0,32);
            feed(32,32,0); write_rq(32,32);
            finish(32,32,0);
            next_epoch();
            submit(0,4,32,DST);
            launch();
            feed(0,32,0); write_rq(0,32);
            finish(0,32,0);
            feed(32,32,0);
            next_epoch();
            submit(0,4,64,DST);
            launch();
            feed(0,32,0); write_rq(0,32);
            feed(32,32,1); write_rq(32,32);
            finish(32,32,0);
            reap(0,64,0);
            if (tokens != 3 || posted != 5 || fences != 3) $fatal(1,"limit accounting");
            $display("PASS missing terminal at device limit, bounded discard, exact limit and recovery");
            $finish;
        end
        submit(0,4,96,DST);
        submit(1,4,32,DST);
        launch();
        feed(0,32,0); write_rq(0,32);
        feed(32,32,0); write_rq(32,32);
        feed(64,3,1); write_rq(64,3);
        mmio(0,20,0);
        finish(64,3,0);
        reap(0,67,0);
        launch();
        feed(0,32,1); write_rq(0,32);
        finish(0,32,0);
        reap(1,32,0);
        submit(2,4,32,DST);
        launch();
        feed(0,32,0); write_rq(0,32);
        finish(0,32,0);
        feed(32,7,1);
        reap(2,32,4);
        submit(3,4,32,DST);
        launch();
        feed(0,1,1); write_rq(0,1);
        finish(0,1,1);
        reap(3,1,5);
        submit(4,3,32,DST); reap(4,0,1);
        submit(5,4,31,DST); reap(5,0,1);
        submit(6,4,64,64'hffffffffffffffe0); reap(6,0,1);
        submit(7,4,32,DST+1); reap(7,0,1);
        submit(8,4,32,DST);
        read_rq(SRC,0); cpl(SRC,0,32'h356d6163,4);
        reap(8,0,2);
        submit(9,4,32,DST);
        read_rq(SRC,0); cpl(SRC,0,REQUEST,8);
        reap(9,0,2);
        submit(10,4,32,DST);
        read_rq(SRC,0); cpl(SRC,31,REQUEST,4);
        repeat (4) tick();
        mmio(0,20,10);
        cpl(SRC,0,REQUEST,4);
        reap(10,0,2);

        // A queue reset during partial output fences the last complete line.
        submit(11,4,96,DST);
        launch();
        feed(0,32,0); write_rq(0,32);
        feed(32,7,0);
        mmio(1,28,1);
        finish(0,32,0);
        next_epoch();
        // An offered MWr and both beats survive FLR, with no fresh MRd.
        submit(0,4,64,DST);
        launch();
        feed(0,32,0);
        repeat (2) tick();
        recovery_request = 1;
        repeat (10) tick();
        if (recovery_ack) $fatal(1,"early FLR ack on offered MWr");
        write_rq(0,32);
        while (!recovery_ack) tick();
        recovery_request = 0;
        next_epoch();
        // A pending fence owns its completion through FLR.
        submit(0,4,32,DST);
        launch();
        feed(0,17,1); write_rq(0,17);
        read_rq(DST,31);
        recovery_request = 1;
        repeat (15) tick();
        cpl(DST,0,REQUEST,4);
        if (recovery_ack) $fatal(1,"early FLR ack on foreign completion");
        cpl(DST,31,line(0,17),4);
        while (!recovery_ack) tick();
        recovery_request = 0;
        next_epoch();
        // Hard link loss is allowed to abandon an outstanding command.
        submit(0,4,32,DST);
        read_rq(SRC,0);
        requester_link_reset = 1;
        repeat (3) tick();
        requester_link_reset = 0;
        next_epoch();

        submit(0,4,32,DST);
        launch();
        feed(0,31,1); write_rq(0,31);
        finish(0,31,0);
        reap(0,31,0);

        // A codec error after partial delivery cannot bypass the fence.
        submit(1,4,64,DST);
        launch();
        feed(0,32,0); write_rq(0,32);
        codec_error = 1;
        tick();
        codec_error = 0;
        repeat (10) tick();
        if (dut.reset_ack) $fatal(1,"early queue reset after codec error");
        finish(0,32,0);
        next_epoch();
        // A doorbell without the staged words sets queue error.
        mmio(1,16,1);
        mmio(0,8,20);
        mmio(1,28,1);
        next_epoch();
        if (tokens != 9 || posted != 11 || fences != 8) $fatal(1,"request accounting");
        $display("PASS cam3 BAR queue, payloads, readbacks, capacity, tags, reset and FLR. tokens=%0d writes=%0d fences=%0d epochs=%0d",tokens,posted,fences,epoch);
        $finish;
    end
endmodule
