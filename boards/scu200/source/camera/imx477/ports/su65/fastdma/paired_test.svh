    // Use unrelated edges at nominal codec and PCIe frequencies. Model a
    // 64-entry FWFT CDC with three-cycle delays on both visible pointers.
    localparam int W = LINES == 2 ? 192 : 1920;
    localparam int H = LINES == 2 ? 8 : 1088;
    localparam int YP = LINES == 2 ? 256 : 2048;
    localparam int CP = LINES == 2 ? 128 : 1024;
    localparam int VISIBLE = LINES == 2 ? 8 : 1080;
    localparam int RAW_BYTES = W*H*3/2;
    localparam logic [63:0] FRAME_BASE = 64'h84c00000;
    localparam logic [63:0] FRAME_ID = 64'h1122334455667788;
    localparam logic [63:0] TICKS = 64'h123456789abcdef0;
    logic codec_clk = 0;
    always #2.667 codec_clk = !codec_clk;
    logic encoded_valid = 0, encoded_last = 0, picture_valid = 0, abort = 0;
    logic [7:0] encoded_data;
    wire encoded_ready, picture_ready, capture_retire, byte_valid, byte_last;
    wire [67:0] byte_data;
    wire byte_key, read_owner, read_idle, error, ar_req, rready;
    wire [63:0] araddr;
    wire [7:0] arlen;
    integer write_ptr = 0, read_ptr = 0, wr_a = 0, wr_b = 0, wr_c = 0;
    integer rd_a = 0, rd_b = 0, rd_c = 0;
    logic [68:0] fifo [0:63];
    wire byte_ready = write_ptr-rd_c < 63;
    always @(posedge codec_clk) begin
        rd_a <= read_ptr; rd_b <= rd_a; rd_c <= rd_b;
        if (byte_valid && byte_ready) begin
            if (!byte_key || byte_data[67:64] !== (encoded_valid ? 4'd1 : 4'd8))
                $fatal(1,"bad CPR3 keep/key");
            fifo[write_ptr%64] <= {byte_last,byte_data};
            write_ptr <= write_ptr+1;
        end
        if (capture_retire) picture_valid <= 0;
    end
    always @(posedge clk) begin
        wr_a <= write_ptr; wr_b <= wr_a; wr_c <= wr_b;
        if (av1_valid && av1_ready) read_ptr <= read_ptr+1;
    end
    always @* begin
        av1_valid = wr_c != read_ptr;
        {av1_last,av1_data} = fifo[read_ptr%64];
    end

    integer cycle = 0, start_cycle = 0, peak = 0;
    integer burst_in = 0, burst_out = 0, issue_offset = 0, receive_offset = 0;
    integer due [0:3], ends [0:3];
    logic block_ar = 0, inject_error = 0;
    wire arready = !block_ar && cycle%17 != 4;
    wire rvalid = burst_out < burst_in && cycle >= due[burst_out%4];
    wire rlast = receive_offset + 1 == ends[burst_out%4];
    function automatic [7:0] raw_byte(input integer p);
        raw_byte = (p >> 5)*29 + (p & 31)*11 + (p >> 13);
    endfunction
    function automatic [255:0] raw_beat(input integer p);
        for (integer i=0; i<32; i++)
            raw_beat[8*i+:8] = raw_byte(p*32+i);
    endfunction
    wire [255:0] rdata = raw_beat(receive_offset);
    function automatic [63:0] pitched(input integer b);
        integer pos;
        begin
            pos = b*32;
            if (pos < W*H) pitched = FRAME_BASE + (pos/W)*YP + (pos%W);
            else begin
                pos = pos - W*H;
                pitched = FRAME_BASE + H*YP + (pos/(W/2))*CP + (pos%(W/2));
            end
        end
    endfunction
    always @(posedge codec_clk) begin
        cycle <= cycle+1;
        if (error && !inject_error) $fatal(1,"paired reader error at cycle %d",cycle);
        if (burst_in-burst_out > 4) $fatal(1,"too many outstanding reads");
        if (peak < burst_in-burst_out) peak <= burst_in-burst_out;
        if (ar_req && arready) begin
            if (!read_owner || araddr !== pitched(issue_offset) || arlen > 3 ||
                araddr[11:0]+32*(arlen+1) > 4096 || araddr+arlen*32 != pitched(issue_offset+arlen))
                $fatal(1,"AXI burst at %h expected %h len %d",araddr,pitched(issue_offset),arlen);
            ends[burst_in%4] <= issue_offset + arlen + 1;
            due[burst_in%4] <= cycle + 48 + (cycle%9);
            issue_offset <= issue_offset + arlen + 1;
            burst_in <= burst_in+1;
        end
        if (rvalid && rready) begin
            if (!read_owner) $fatal(1,"lost read owner");
            receive_offset <= receive_offset+1;
            if (rlast) burst_out <= burst_out+1;
        end
    end
    av1_paired_source_output #(.PAIR_METADATA(1),.RESULT_WIDTH(68),
        .WIDTH(W),.HEIGHT(H),.VISIBLE_HEIGHT(VISIBLE),.Y_PITCH(YP),.C_PITCH(CP)) pair (
        .clk(codec_clk), .reset, .abort, .encoded_valid, .encoded_last, .encoded_key(1'b1),
        .encoded_data, .encoded_ready, .picture_valid, .picture_good(1'b1), .picture_ready,
        .picture_base(FRAME_BASE), .picture_frame_id(FRAME_ID), .picture_capture_ticks(TICKS),
        .capture_retire, .byte_valid, .byte_last, .byte_key, .byte_data, .byte_ready,
        .read_owner, .read_idle, .error, .arvalid(ar_req), .araddr, .arlen, .arready,
        .rvalid, .rlast, .rdata, .rresp({inject_error,1'b0}), .rready
    );

    integer prefix, packet_len, line_base;
    logic [511:0] expected_footer;
    function automatic [7:0] expected(input integer p);
        if (p < prefix) expected = pixel(p);
        else if (p < prefix+RAW_BYTES) expected = raw_byte(p-prefix);
        else if (p < packet_len) expected = expected_footer[(p-prefix-RAW_BYTES)*8+:8];
        else expected = 0;
    endfunction
    logic tail_due = 0;
    logic [31:0] expected_fence;
    integer pcie_ticks = 0;
    always @(posedge clk) begin
        pcie_ticks <= pcie_ticks+1;
        if (rq_valid && rq_ready && rq_user[7:0] != 15) begin
            if (tail_due != rq_last || line_base >= packet_len)
                $fatal(1,"extra or misordered MWr");
            if (!tail_due) begin
                if (rq_keep !== 8'hff || rq_user !== 62'hff || rq_data[127:64] !== 64'h808 ||
                    rq_data[63:0] !== DST+line_base) $fatal(1,"bad MWr header %h",rq_data);
                expected_fence <= rq_data[159:128];
                for (integer j=0; j<16; j++)
                    if (rq_data[128+8*j+:8] !== expected(line_base+j))
                        $fatal(1,"MWr head offset %d expected %h got %h",line_base+j,expected(line_base+j),rq_data[128+8*j+:8]);
            end else begin
                if (rq_keep !== 8'h0f || rq_user !== 0) $fatal(1,"bad MWr tail");
                for (integer j=0; j<16; j++)
                    if (rq_data[8*j+:8] !== expected(line_base+16+j))
                        $fatal(1,"MWr tail offset %d expected %h got %h",line_base+16+j,expected(line_base+16+j),rq_data[8*j+:8]);
                line_base <= line_base+32;
            end
            tail_due <= !tail_due;
        end
    end
    task automatic send_av1;
        begin
            @(negedge codec_clk);
            for (integer i=0; i<prefix; i++) begin
                encoded_valid = 1;
                encoded_last = i == prefix-1;
                encoded_data = pixel(i);
                while (!encoded_ready) @(negedge codec_clk);
                @(negedge codec_clk);
            end
            encoded_valid = 0;
            encoded_last = 0;
            picture_valid = 1;
            start_cycle = cycle;
        end
    endtask
    task automatic transfer(input integer seq, input integer size);
        integer elapsed;
        begin
            prefix = size;
            issue_offset = 0;
            receive_offset = 0;
            line_base = 0;
            packet_len = RAW_BYTES + prefix + 64;
            expected_footer = {80'd0,16'(H),16'(VISIBLE),16'(W),32'(RAW_BYTES),32'(prefix),
                16'd64,16'd3,32'h33525043,96'd0,32'd187500000,TICKS,FRAME_ID};
            submit(seq,4,4194304,DST);
            launch();
            fork
                send_av1();
                begin
                    while (!(rq_valid && rq_user[7:0] == 15)) begin
                        rq_ready = (pcie_ticks%7 != 1 && pcie_ticks%511 >= 11);
                        tick();
                    end
                    rq_ready = 0;
                end
            join
            elapsed = cycle-start_cycle;
            if (line_base != ((packet_len+31)&~31) || tail_due || !read_idle || picture_valid ||
                receive_offset*32 != RAW_BYTES || issue_offset != receive_offset)
                $fatal(1,"packet/read accounting");
            read_rq(DST+line_base-32,31);
            cpl(DST+line_base-32,31,expected_fence,4);
            reap(seq,packet_len,0);
            if (elapsed > 1000000 || peak != 4) $fatal(1,"throughput shortfall %0d",elapsed);
            if (LINES != 2)
                $display("PASS CPR3 raw=%0d prefix=%0d footer=64 cycles_to_fence=%0d bursts=%0d max_pending=%0d",RAW_BYTES,prefix,elapsed,burst_in,peak);
        end
    endtask
    task automatic check_abort(input bit fail_rresp);
        begin
            prefix = 1;
            issue_offset = 0;
            receive_offset = 0;
            block_ar = !fail_rresp;
            inject_error = fail_rresp;
            send_av1();
            if (fail_rresp) begin
                while (!error) @(negedge codec_clk);
                if (burst_in-burst_out != 4) $fatal(1,"missing outstanding bursts at RRESP failure");
            end else begin
                while (!ar_req) @(negedge codec_clk);
                repeat (2) @(negedge codec_clk);
            end
            abort = 1;
            picture_valid = 0;
            if (!fail_rresp) begin
                repeat (6) begin
                    @(negedge codec_clk);
                    if (ar_req !== 1 || araddr !== FRAME_BASE || !read_owner || read_idle)
                        $fatal(1,"held AXI read lost during abort");
                end
                block_ar = 0;
            end
            while (!read_idle) begin
                if (!read_owner || byte_valid || picture_ready) $fatal(1,"unsafe abort");
                @(negedge codec_clk);
            end
            repeat (2) @(negedge codec_clk);
            if (burst_in != burst_out || read_owner || error || !read_idle || receive_offset != issue_offset)
                $fatal(1,"read did not drain");
            abort = 0;
            inject_error = 0;
            @(negedge codec_clk);
            if (!encoded_ready) $fatal(1,"reader did not recover");
        end
    endtask
    initial begin
        repeat (5) tick(); reset = 0;
        if (LINES == 2) begin
            for (integer i=0; i<32; i++) transfer(i,i+1);
            $display("PASS all 32 prefix alignments, pitched raw, CPR3 metadata and padding");
            check_abort(0);
            check_abort(1);
            $display("PASS abort with held AR, RRESP failure with four reads outstanding and recovery");
        end else transfer(0,10874);
        $finish;
    end
endmodule
