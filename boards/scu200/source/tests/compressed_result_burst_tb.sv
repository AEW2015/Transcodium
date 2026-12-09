`timescale 1ns/1ps

module compressed_result_burst_tb #(
    parameter int WRITE_BEATS = 1,
    parameter int READ_BEATS = 1,
    parameter int FRAME_BYTES = 32797,
    parameter int RESPONSE_CYCLES = 24
);
    localparam logic [63:0] BASE = 64'h8000_0000;
    localparam int STRIDE = ((FRAME_BYTES + 4095) / 4096) * 4096;
    localparam int SLOT_WORDS = STRIDE / 32;
    localparam int SMALL_BYTES = 4219;

    logic clk = 0, reset = 1, quiesce = 0;
    always #2 clk = ~clk;
    logic storage_idle, protocol_error;
    logic result_open_valid = 0, result_open_slot = 0, result_open_ready;
    logic [31:0] result_open_tag;
    logic [63:0] result_open_pts;
    logic result_valid = 0, result_slot = 0, result_last = 0, result_ready;
    logic [7:0] result_data;
    logic result_commit_valid, result_commit_slot, result_commit_ready = 0;
    logic [7:0] result_commit_status;
    logic drain_open_valid = 0, drain_open_slot = 0, drain_open_ready;
    logic [31:0] drain_open_bytes, drain_tag;
    logic [63:0] drain_pts;
    logic drain_valid, drain_last, drain_ready, drain_done, drain_done_slot;
    logic drain_done_ready = 0, drain_enable = 0;
    logic [255:0] drain_data;
    logic [31:0] drain_keep;
    logic [7:0] drain_status;
    logic arvalid, arready, rvalid, rready, rlast;
    logic [63:0] araddr;
    logic [7:0] arlen;
    wire [2:0] arsize;
    wire [1:0] arburst;
    logic [255:0] rdata;
    logic [1:0] rresp = 0;
    logic awvalid, awready, wvalid, wready, wlast, bvalid, bready;
    logic [63:0] awaddr;
    logic [7:0] awlen;
    wire [2:0] awsize;
    wire [1:0] awburst;
    logic [255:0] wdata;
    logic [31:0] wstrb;
    logic [1:0] bresp = 0;

    compressed_result_slots #(
        .CAPACITY_BEATS(SLOT_WORDS), .BASE(BASE), .SLOT_STRIDE(64'(STRIDE)),
        .RESULT_WRITE_BURST_BEATS(WRITE_BEATS), .RESULT_READ_BURST_BEATS(READ_BEATS)
    ) dut (.*);

    logic [255:0] memory [0 : 2 * SLOT_WORDS - 1];
    int cycles = 0;
    int aw_count[2], ar_count[2], b_count[2], writes[2], reads[2], drained[2];
    int write_slot, read_slot, wleft, rleft, b_due, r_due;
    int produced_cycle[2], readback_cycle[2];
    bit b_pending, read_write_overlap;

    function automatic int size(input int slot);
        return slot == 0 ? FRAME_BYTES : SMALL_BYTES;
    endfunction

    function automatic logic [31:0] keep(input int left);
        return left >= 32 ? '1 : (32'h1 << left) - 1'b1;
    endfunction

    function automatic logic [7:0] payload(input int slot, input int index);
        return 8'(slot * 51 + index * 29 + (index >> 5));
    endfunction

    task automatic check_address(input logic [63:0] addr, input int words,
                                 input int count, input int limit, input int slot);
        int expected;
        expected = (size(slot) + 31) / 32 - count;
        if (expected > limit) expected = limit;
        if (addr != BASE + STRIDE * slot + 32 * count ||
            words != expected || expected <= 0 ||
            int'(addr[11:0]) + 32 * words > 4096)
            $fatal(1, "Unexpected transaction slot=%0d address=%0h words=%0d expected=%0d",
                   slot, addr, words, expected);
    endtask

    assign awready = !reset && wleft == 0 && !b_pending;
    assign wready = !reset && cycles % 11 != 0;
    assign bvalid = b_pending && cycles >= b_due;
    assign arready = !reset && rleft == 0;
    assign rvalid = rleft != 0 && cycles >= r_due;
    assign rlast = rleft == 1;
    assign rdata = memory[read_slot * SLOT_WORDS + reads[read_slot]];
    assign drain_ready = drain_enable && cycles % 13 != 0;

    always @(posedge clk) begin
        if (reset) begin
            cycles <= 0;
            write_slot <= 0;
            read_slot <= 0;
            wleft <= 0;
            rleft <= 0;
            b_pending <= 0;
            read_write_overlap <= 0;
            for (int i = 0; i < 2; i++) begin
                aw_count[i] <= 0;
                ar_count[i] <= 0;
                b_count[i] <= 0;
                writes[i] <= 0;
                reads[i] <= 0;
                drained[i] <= 0;
            end
        end else begin
            cycles <= cycles + 1;
            if (protocol_error) $fatal(1, "Unexpected slot protocol error");
            if (awvalid && awready) begin
                int slot;
                slot = awaddr >= BASE + STRIDE;
                check_address(awaddr, int'(awlen) + 1, writes[slot], WRITE_BEATS, slot);
                write_slot <= slot;
                aw_count[slot] <= aw_count[slot] + 1;
                wleft <= int'(awlen) + 1;
                if (awsize != 5 || awburst != 1) $fatal(1, "Bad AW size or burst type");
            end
            if (wvalid && wready) begin
                int offset;
                offset = writes[write_slot] * 32;
                if (wleft == 0 || wlast !== (wleft == 1) ||
                    wstrb !== keep(size(write_slot) - offset))
                    $fatal(1, "Incorrect W ownership, tail, or strobe");
                for (int i = 0; i < 32; i++)
                    if (wstrb[i] && wdata[8*i +: 8] !== payload(write_slot, offset+i))
                        $fatal(1, "Incorrect written byte at %0d", offset+i);
                memory[write_slot * SLOT_WORDS + writes[write_slot]] <= wdata;
                writes[write_slot] <= writes[write_slot] + 1;
                wleft <= wleft - 1;
                if (wlast) begin
                    b_pending <= 1;
                    b_due <= cycles + RESPONSE_CYCLES;
                end
            end
            if (bvalid && bready) begin
                b_pending <= 0;
                b_count[write_slot] <= b_count[write_slot] + 1;
            end
            if (result_commit_valid &&
                (writes[result_commit_slot] != (size(result_commit_slot) + 31) / 32 ||
                 b_count[result_commit_slot] != aw_count[result_commit_slot]))
                $fatal(1, "Result committed before all writes and write responses");
            if (arvalid && arready) begin
                int slot;
                slot = araddr >= BASE + STRIDE;
                check_address(araddr, int'(arlen) + 1, reads[slot], READ_BEATS, slot);
                read_slot <= slot;
                ar_count[slot] <= ar_count[slot] + 1;
                rleft <= int'(arlen) + 1;
                r_due <= cycles + RESPONSE_CYCLES;
                if (arsize != 5 || arburst != 1) $fatal(1, "Bad AR size or burst type");
            end
            if (rvalid && rready) begin
                reads[read_slot] <= reads[read_slot] + 1;
                rleft <= rleft - 1;
            end
            if ((rleft != 0 && write_slot != read_slot) && (wleft != 0 || b_pending))
                read_write_overlap <= 1;
            if (drain_valid && drain_ready) begin
                int offset;
                offset = drained[read_slot] * 32;
                if (drain_keep !== keep(size(read_slot) - offset) ||
                    drain_last !== (size(read_slot) <= offset + 32))
                    $fatal(1, "Incorrect output tail");
                for (int i = 0; i < 32; i++)
                    if (drain_keep[i] && drain_data[8*i +: 8] !== payload(read_slot, offset+i))
                        $fatal(1, "Incorrect readback byte at %0d", offset+i);
                drained[read_slot] <= drained[read_slot] + 1;
            end
            if (drain_done &&
                (drained[drain_done_slot] != (size(drain_done_slot) + 31) / 32 ||
                 (rleft != 0 && read_slot == int'(drain_done_slot)) || drain_status != 0))
                $fatal(1, "Drain completed before final exact beat");
        end
    end

    task automatic tick;
        @(posedge clk);
        #1;
    endtask

    task automatic produce(input int slot);
        int start;
        result_open_slot = 1'(slot);
        result_open_tag = 32'hcafe0000 + slot;
        result_open_pts = 64'h12345678 + 64'(slot);
        result_open_valid = 1;
        do @(posedge clk); while (!result_open_ready);
        #1;
        result_open_valid = 0;
        result_slot = 1'(slot);
        start = cycles;
        for (int i = 0; i < size(slot); i++) begin
            result_valid = 1;
            result_data = payload(slot, i);
            result_last = i + 1 == size(slot);
            do @(posedge clk); while (!result_ready);
            #1;
        end
        result_valid = 0;
        while (!result_commit_valid) tick();
        produced_cycle[slot] = cycles - start;
        if (result_commit_slot != 1'(slot) || result_commit_status)
            $fatal(1, "Incorrect result commit");
        result_commit_ready = 1;
        tick();
        result_commit_ready = 0;
    endtask

    task automatic drain(input int slot);
        int start;
        drain_open_slot = 1'(slot);
        drain_open_bytes = size(slot);
        drain_open_valid = 1;
        do @(posedge clk); while (!drain_open_ready);
        if (drain_tag !== (32'hcafe0000 + slot) || drain_pts !== (64'h12345678 + 64'(slot)))
            $fatal(1, "Wrong result tag or presentation timestamp");
        #1;
        drain_open_valid = 0;
        start = cycles;
        drain_enable = 1;
        while (!drain_done) tick();
        readback_cycle[slot] = cycles - start;
        if (drain_done_slot != 1'(slot)) $fatal(1, "Wrong completed slot");
        drain_enable = 0;
        drain_done_ready = 1;
        tick();
        drain_done_ready = 0;
    endtask

    initial begin
        if (FRAME_BYTES < SMALL_BYTES || RESPONSE_CYCLES < 1)
            $fatal(1, "Expected a result of at least %0d bytes and positive memory response latency", SMALL_BYTES);
        repeat (4) tick();
        reset = 0;
        tick();
        produce(0);
        fork
            drain(0);
            produce(1);
        join
        drain(1);
        if (!storage_idle || !read_write_overlap) $fatal(1, "Did not release or overlap the two slots");
        for (int slot = 0; slot < 2; slot++) begin
            int words;
            words = (size(slot) + 31) / 32;
            if (aw_count[slot] != (words + WRITE_BEATS - 1) / WRITE_BEATS ||
                ar_count[slot] != (words + READ_BEATS - 1) / READ_BEATS)
                $fatal(1, "Unexpected address transaction count");
        end
        $display("RESULT_BURST_PASS write=%0d read=%0d bytes=%0d aw=%0d ar=%0d commit_cycles=%0d drain_cycles=%0d overlap=%b",
                 WRITE_BEATS, READ_BEATS, FRAME_BYTES, aw_count[0], ar_count[0],
                 produced_cycle[0], readback_cycle[0], read_write_overlap);
        $finish;
    end
    initial begin
        #(12ns * 8 * FRAME_BYTES + 10ms);
        $fatal(1, "Timed out at cycle %0d with AW=%p AR=%p writes=%p reads=%p drained=%p",
               cycles, aw_count, ar_count, writes, reads, drained);
    end
endmodule
