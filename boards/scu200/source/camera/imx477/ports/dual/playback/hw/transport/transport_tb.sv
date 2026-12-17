`timescale 1ns/1ps
// Full-sized diagnostic jobs. The PCIe root, LPDDR5 and codec are models.
// Check every 256-bit source beat reaching the codec and every 64-bit
// synthetic result word reaching the host, including the final partial line.
module transport_tb;
    localparam int INPUT_BYTES = 4147200, CAPACITY = 4194304, FRAMES = 3;
    localparam logic [31:0] FOURCC = 32'h38797579;
    localparam logic [63:0] SRC = 64'h300000000, DST = 64'h400000000;
    logic clk = 0, reset = 1;
    always #4 clk = !clk;
    int cycles;
    logic [255:0] cq_data, rc_data;
    logic [87:0] cq_user;
    logic [42:0] rc_user;
    logic [7:0] cq_keep;
    logic cq_valid, rc_valid;
    wire [255:0] cc_data, rq_data;
    wire [61:0] rq_user;
    wire [7:0] rq_keep, cc_keep;
    wire cq_ready, cc_valid, cc_last, rq_valid, rq_last;
    wire hevc_valid, hevc_last, av1_ready, codec_reset;
    wire [287:0] hevc_data;
    wire arvalid, awvalid, wvalid, rready, bready, wlast;
    wire [63:0] araddr, awaddr;
    wire [7:0] arlen, awlen;
    wire [255:0] wdata;
    wire [31:0] wstrb;
    logic [255:0] ddr [0:524287];
    int write_word, read_word, writes, reads, wleft, rleft;
    int received, produced, images;
    logic bvalid, replying, codec_link_ready = 1;
    wire wready = wleft > 0 && cycles % 9 != 0;
    wire rvalid = rleft > 0;
    wire hevc_ready = !replying && cycles % 5 != 0;
    // Integral 136-byte CPR8 records followed by a 64-byte footer.
    function automatic int size(input int index);
        return 136 * (24999 + index) + 64;
    endfunction
    function automatic logic [63:0] result_word(input int index, offset);
        return {32'(index + 1), 32'(offset ^ 32'ha53c78f0)};
    endfunction
    wire [67:0] av1_data = {4'd8, result_word(images, produced)};
    wire av1_last = produced + 8 == size(images);
    int bytes_left, read_offset;
    wire rq_ready = bytes_left == 0 && cycles % 7 != 0;

    pcie_queued_codec_transport #(
        .INPUT_CAPACITY_BEATS(INPUT_BYTES/32), .CAPACITY_BEATS(CAPACITY/32),
        .INPUT_BASE(64'h80000000), .RESULT_BASE(64'h80800000),
        .SLOT_STRIDE(64'h400000), .INPUT_SLOT_STRIDE(64'h400000),
        .INPUT_WIDTH(288), .INPUT_FOURCC(FOURCC), .RESULT_WIDTH(68),
        .READ_WINDOW(4), .MAX_RX_REQUEST(128), .RX_FILL_SKID(1),
        .INPUT_WRITE_BURST_BEATS(16), .INPUT_READ_BURST_BEATS(16),
        .RESULT_WRITE_BURST_BEATS(16), .RESULT_READ_BURST_BEATS(16)
    ) dut (
        .clk, .reset, .bme(1'b1), .memory_ready(1'b1),
        .recovery_request(1'b0), .requester_link_reset(1'b0),
        .cq_data, .cq_user, .cq_keep, .cq_valid, .cq_last(1'b1), .cq_ready,
        .cc_data, .cc_keep, .cc_valid, .cc_last, .cc_ready(1'b1),
        .rq_data, .rq_user, .rq_keep, .rq_valid, .rq_last, .rq_ready,
        .rc_data, .rc_user, .rc_valid, .codec_reset, .codec_link_ready, .codec_error(1'b0),
        .codec_needs_independent(1'b0), .hevc_valid, .hevc_ready, .hevc_last, .hevc_data,
        .av1_valid(replying), .av1_ready, .av1_last, .av1_keyframe(1'b1), .av1_data,
        .codec_fence_ready(1'b1),
        .arvalid, .araddr, .arlen, .arready(rleft == 0), .rready, .rvalid, .rlast(rleft == 1),
        .rresp(2'd0), .rdata(ddr[read_word]), .awvalid, .awaddr, .awlen, .awready(wleft == 0),
        .wvalid, .wready, .wdata, .wstrb, .wlast, .bvalid, .bready, .bresp(2'd0)
    );

    always @(posedge clk) begin
        cycles <= cycles + 1;
        if (cycles > 10000000) $fatal(1,"transport timeout");
        codec_link_ready <= !codec_reset;
        if (awvalid && wleft == 0) begin
            if (awaddr[63:24] != 40'h80 || awlen > 15 || awaddr[11:0]+32*(awlen+1)>4096)
                $fatal(1,"invalid DDR write address");
            write_word <= awaddr[23:5];
            wleft <= awlen + 1;
        end
        if (wvalid && wready) begin
            if (wlast != (wleft == 1) || (wstrb != '1 && !wlast)) $fatal(1,"DDR write burst");
            for (int b=0; b<32; b++) if (wstrb[b]) ddr[write_word][b*8 +: 8] <= wdata[b*8 +: 8];
            write_word <= write_word + 1;
            writes <= writes + 1;
            wleft <= wleft - 1;
            bvalid <= wlast;
        end
        if (bready && bvalid) bvalid <= 0;
        if (arvalid && rleft == 0) begin
            if (araddr[63:24] != 40'h80 || arlen > 15 || araddr[11:0]+32*(arlen+1)>4096)
                $fatal(1,"invalid DDR read address");
            read_word <= araddr[23:5];
            rleft <= arlen + 1;
        end
        if (rvalid && rready) begin
            read_word <= read_word + 1;
            rleft <= rleft - 1;
            reads <= reads + 1;
        end
        if (hevc_valid && hevc_ready) begin
            if (hevc_last != (received + 32 == INPUT_BYTES) || hevc_data[287:256] != '1)
                $fatal(1,"codec input framing");
            for (int lane=0; lane<8; lane++)
                if (hevc_data[lane*32 +: 32] != images * CAPACITY + received + lane * 4)
                    $fatal(1,"LPDDR5 to codec mismatch at %0d:%0d",images,received);
            received <= hevc_last ? 0 : received + 32;
            if (hevc_last) replying <= 1;
        end
        if (replying && av1_ready) begin
            produced <= av1_last ? 0 : produced + 8;
            if (av1_last) begin
                replying <= 0;
                images <= images + 1;
            end
        end
    end

    logic [7:0] tag;
    logic tail;
    int rx, tx, sent, fences;
    // Complete each 128-byte MRd as one five-beat RC packet.
    always @(posedge clk) begin
        rc_valid <= 0;
        if (bytes_left != 0) begin
            int start, count;
            start = bytes_left == 128 ? 12 : 0;
            count = bytes_left < 32 ? bytes_left : 32 - start;
            rc_data <= 0;
            rc_user <= 0;
            if (start != 0) begin
                rc_data[11:0] <= read_offset[11:0];
                rc_data[28:16] <= 128;
                rc_data[30] <= 1;
                rc_data[42:32] <= 32;
                rc_data[71:64] <= tag;
                rc_user[32] <= 1;
            end
            for (int b=0; b<32; b+=4) if (b>=start && b<start+count) begin
                rc_data[8*b +: 32] <= read_offset+b-start;
                rc_user[b +: 4] <= '1;
            end
            if (bytes_left == count) begin
                rc_user[34] <= 1;
                rc_user[37:35] <= count/4 - 1;
            end
            rc_valid <= 1;
            read_offset <= read_offset + count;
            bytes_left <= bytes_left - count;
        end
        if (rq_valid && rq_ready) begin
            if (tail || rq_data[78:75] == 1) begin
                if (rq_last != tail || !tail && rq_data[63:0] != DST + fences*CAPACITY + sent)
                    $fatal(1,"bad host write header");
                for (int lane=0; lane<2; lane++) begin
                    int offset;
                    offset = sent + lane*8;
                    if (rq_data[(tail?0:128)+lane*64 +: 64] !==
                        (offset < size(fences) ? result_word(fences,offset) : 64'd0))
                        $fatal(1,"codec to host mismatch at %0d:%0d",fences,offset);
                end
                tail <= !tail;
                sent <= sent + 16;
                tx <= tx + 16;
            end else if (rq_data[74:64] == 32) begin
                if (rq_data[63:0] != SRC + (rx/INPUT_BYTES)*CAPACITY + rx%INPUT_BYTES)
                    $fatal(1,"host read offset mismatch");
                tag <= rq_data[103:96];
                read_offset <= rq_data[31:0];
                bytes_left <= 128;
                rx <= rx + 128;
            end else begin
                if (rq_data[74:64] != 1 || sent != ((size(fences)+31)&~31) ||
                    rq_data[63:0] != DST + fences*CAPACITY + sent-32) $fatal(1,"fence offset");
                rc_data <= 0;
                rc_data[11:0] <= rq_data[11:0];
                rc_data[28:16] <= 4;
                rc_data[30] <= 1;
                rc_data[42:32] <= 1;
                rc_data[71:64] <= rq_data[103:96];
                rc_data[127:96] <= 32'(result_word(fences,sent-32));
                rc_user <= 43'h01d_0000_f000;
                rc_valid <= 1;
                fences <= fences + 1;
                sent <= 0;
            end
        end
    end

    task automatic bar(input bit wr, input int address, value);
        while (!cq_ready) @(negedge clk);
        cq_valid = 1;
        cq_user = 0;
        cq_user[40] = 1;
        cq_user[3:0] = '1;
        cq_data = 0;
        cq_data[11:0] = address[11:0];
        cq_data[74:64] = 1;
        cq_data[75] = wr;
        cq_data[103:96] = 8'h57;
        cq_data[159:128] = value;
        cq_keep = wr ? 8'h1f : 8'h0f;
        @(negedge clk);
        cq_valid = 0;
        if (!wr) begin
            while (!cc_valid) @(negedge clk);
            if (!cc_last || cc_keep != 15 || cc_data[127:96] !== value)
                $fatal(1,"BAR %h expected %h got %h",address,value,cc_data[127:96]);
        end
        @(negedge clk);
    endtask
    task automatic submit(input int i);
        int base;
        base = 64 + 64*(i&1);
        bar(1,base,i);
        bar(1,base+4,1);
        bar(1,base+8,i);
        bar(1,base+12,INPUT_BYTES);
        bar(1,base+16,CAPACITY);
        bar(1,base+20,i*CAPACITY);
        bar(1,base+24,SRC[63:32]);
        bar(1,base+28,i*CAPACITY);
        bar(1,base+32,DST[63:32]);
        bar(1,base+36,i);
        bar(1,base+40,0);
        bar(1,base+44,0);
        bar(1,16,i+1);
    endtask
    initial begin
        repeat (5) @(negedge clk);
        reset = 0;
        repeat (5) @(negedge clk);
        bar(0,0,32'h53435003);
        bar(0,4,2);
        bar(0,32,CAPACITY);
        bar(0,36,INPUT_BYTES);
        bar(0,40,FOURCC);
        bar(1,28,1);
        repeat (50) @(negedge clk);
        bar(0,12,1);
        submit(0);
        submit(1);
        for (int i=0; i<FRAMES; i++) begin
            int base;
            base = 256 + 64*(i&1);
            while (fences <= i) @(negedge clk);
            repeat (50) @(negedge clk);
            bar(0,20,i+1);
            bar(0,base,i);
            bar(0,base+4,1);
            bar(0,base+8,i);
            bar(0,base+16,size(i));
            bar(0,base+20,0);
            bar(0,base+24,i);
            bar(0,base+40,size(i));
            bar(1,24,i+1);
            if (i+2 < FRAMES) submit(i+2);
        end
        if (rx != FRAMES*INPUT_BYTES || reads*32 != rx+tx || reads != writes ||
            images != FRAMES || fences != FRAMES) $fatal(1,"transfer accounting");
        $display("YUY8_TRANSPORT_PASS frames=%0d input_bytes=%0d output_padded=%0d DDR_bytes_each_way=%0d",
                 images,rx,tx,reads*32);
        $finish;
    end
endmodule
