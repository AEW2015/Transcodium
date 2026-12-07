`timescale 1ns/1ps

module packet_ddr_buffer_tb #(
    parameter int WRITE_BURST_BEATS = 4,
    parameter int READ_BURST_BEATS = 4,
    parameter int PAGE_OFFSET = 0
);
    localparam logic [63:0] BASE = 64'h8000_0000 + 64'(PAGE_OFFSET);
    localparam int CAPACITY_BEATS = 260;
    localparam int CAPACITY_BYTES = 32 * CAPACITY_BEATS;
    localparam logic [7:0] GUARD = 8'hce;
    logic clk = 0;
    always #5 clk = ~clk;

    logic rst, abort;
    logic command_valid, command_ready;
    logic [31:0] command_tag, command_bytes;
    logic [63:0] command_pts;
    logic in_valid, in_ready, in_last;
    logic [255:0] in_data;
    logic [31:0] in_keep;
    logic packet_valid, packet_ready;
    logic [31:0] packet_tag, packet_bytes;
    logic [63:0] packet_pts;
    logic out_valid, out_ready, out_last;
    logic [255:0] out_data;
    logic [31:0] out_keep;
    logic completion_valid, completion_ready, completion_error;
    logic arvalid, arready, rvalid, rready, rlast;
    logic [63:0] araddr;
    wire [7:0] arlen;
    logic [255:0] rdata;
    logic [1:0] rresp;
    logic awvalid, awready, wvalid, wready, bvalid, bready;
    logic [63:0] awaddr;
    wire [7:0] awlen;
    logic [255:0] wdata;
    logic [31:0] wstrb;
    wire wlast;
    logic [1:0] bresp;

    packet_ddr_buffer #(
        .CAPACITY_BEATS(CAPACITY_BEATS), .BASE(BASE),
        .WRITE_BURST_BEATS(WRITE_BURST_BEATS), .READ_BURST_BEATS(READ_BURST_BEATS)
    ) dut (.*);

    logic [7:0] memory [0:CAPACITY_BYTES-1];
    integer cycles, seed, advertised_bytes, write_words, read_words, write_left;
    integer aw_count, b_count, out_words, passed, aw_stalls, w_stalls, b_waits, page_cuts;
    integer b_due, r_due, read_left, ar_count, read_fault_at;
    bit b_pending, r_pending, hold_aw, hold_w, hold_b, fail_write, fail_read;
    bit hold_ar, hold_r, bad_early_last, bad_late_last;
    logic old_aw_stall, old_w_stall, old_ar_stall, old_out_stall;
    logic [71:0] old_aw, old_ar;
    logic [288:0] old_w, old_out;

    function automatic logic [7:0] payload_byte(input integer addr);
        return 8'(91 * seed + 37 * addr + (addr >> 5));
    endfunction
    function automatic logic [31:0] expected_keep(input integer left);
        if (left >= 32) return '1;
        return (32'h1 << left) - 1'b1;
    endfunction
    function automatic integer burst_words(input integer offset, input integer bytes,
                                           input integer limit = WRITE_BURST_BEATS);
        integer words, page_room;
        begin
            words = (bytes - offset + 31) / 32;
            page_room = (4096 - ((PAGE_OFFSET + offset) % 4096)) / 32;
            if (words > limit) words = limit;
            if (words > page_room) words = page_room;
            return words;
        end
    endfunction

    assign awready = !hold_aw && !b_pending && write_left == 0 && cycles % 5 >= 2;
    assign wready = !hold_w && cycles % 4 >= 2;
    assign bvalid = b_pending && !hold_b && cycles >= b_due;
    assign bresp = fail_write ? 2'b10 : 2'b00;
    assign arready = !hold_ar && !r_pending && cycles % 3 != 0;
    assign rvalid = !hold_r && r_pending && cycles >= r_due;
    assign rresp = (fail_read || read_words == read_fault_at) ? 2'b11 : 2'b00;
    assign rlast = bad_early_last || read_left == (bad_late_last ? -1 : 1);
    for (genvar byte_lane = 0; byte_lane < 32; byte_lane++) begin : model_read_data
        assign rdata[byte_lane*8+:8] = memory[read_words*32+byte_lane];
    end

    // Validate AXI geometry and byte lanes independently of the RTL burst
    // counters. One B response is offered only after the correct WLAST.
    always @(posedge clk) begin : memory_model
        integer words, offset;
        if (rst) begin
            cycles <= 0;
            aw_stalls <= 0;
            w_stalls <= 0;
            b_waits <= 0;
            page_cuts <= 0;
            old_aw_stall <= 0;
            old_w_stall <= 0;
            old_ar_stall <= 0;
            old_out_stall <= 0;
            write_left <= 0;
            b_pending <= 0;
            r_pending <= 0;
            read_left <= 0;
        end else begin
            cycles <= cycles + 1;
            if (old_aw_stall && (!awvalid || {awaddr,awlen} !== old_aw))
                $fatal(1,"AW changed while stalled");
            if (old_w_stall && (!wvalid || {wdata,wstrb,wlast} !== old_w))
                $fatal(1,"W changed while stalled");
            if (old_ar_stall && (!arvalid || {araddr,arlen} !== old_ar))
                $fatal(1,"AR changed while stalled");
            if (old_out_stall && !abort &&
                (!out_valid || {out_data,out_keep,out_last} !== old_out))
                $fatal(1,"Output changed while stalled");
            old_aw_stall <= awvalid && !awready;
            old_w_stall <= wvalid && !wready;
            old_ar_stall <= arvalid && !arready;
            old_out_stall <= out_valid && !out_ready;
            old_aw <= {awaddr,awlen};
            old_w <= {wdata,wstrb,wlast};
            old_ar <= {araddr,arlen};
            old_out <= {out_data,out_keep,out_last};
            if (awvalid && !awready) aw_stalls <= aw_stalls + 1;
            if (wvalid && !wready) w_stalls <= w_stalls + 1;
            if (bready && !bvalid) b_waits <= b_waits + 1;

            if (awvalid && awready) begin
                offset = write_words * 32;
                words = burst_words(offset, advertised_bytes);
                if (awaddr !== BASE + 64'(offset) || int'(awlen)+1 != words ||
                    offset >= advertised_bytes || (int'(awaddr[11:0])+32*words > 4096) ||
                    b_pending || write_left != 0)
                    $fatal(1, "Bad AW address/length/ownership at offset %0d. Actual %0h/%0d, expected %0d beats",
                           offset, awaddr, awlen, words);
                if (int'(awaddr[11:0])+32*words == 4096 && offset+32*words < advertised_bytes)
                    page_cuts <= page_cuts + 1;
                aw_count <= aw_count + 1;
                write_left <= words;
            end
            if (wvalid && wready) begin
                offset = write_words * 32;
                if (write_left == 0 || b_pending || wlast !== (write_left == 1) ||
                    wstrb !== expected_keep(advertised_bytes - offset))
                    $fatal(1,"Bad W ownership, strobe or WLAST at %0d", offset);
                for (integer i=0; i<32; ++i) begin
                    if (wdata[i*8 +: 8] !== payload_byte(offset+i))
                        $fatal(1,"Payload changed on DDR W byte %0d", offset+i);
                    if (wstrb[i]) memory[offset+i] <= wdata[i*8 +: 8];
                end
                write_words <= write_words + 1;
                write_left <= write_left - 1;
                if (wlast) begin
                    b_pending <= 1;
                    b_due <= cycles + 4 + (cycles % 7);
                end
            end
            if (bvalid && bready) begin
                b_pending <= 0;
                b_count <= b_count + 1;
            end
            if ((packet_valid || completion_valid) && (write_left != 0 || b_pending))
                $fatal(1,"Packet published with an outstanding write response");
            if (arvalid && arready) begin
                offset = read_words * 32;
                words = burst_words(offset, advertised_bytes, READ_BURST_BEATS);
                if (araddr !== BASE + 64'(offset) || int'(arlen)+1 != words || offset >= advertised_bytes)
                    $fatal(1,"Invalid packet AR address or burst length");
                ar_count <= ar_count+1;
                read_left <= words;
                r_due <= cycles + 3;
                r_pending <= 1;
            end
            if (rvalid && rready) begin
                read_words <= read_words+1;
                read_left <= read_left-1;
                r_due <= cycles+1+(cycles % 3);
                if (rlast) r_pending <= 0;
            end
        end
    end

    // The one-beat experiment must reproduce the archived scalar case at the
    // interface, including latency, backpressure, and failure/drain outcomes.
    task automatic tick;
        @(posedge clk);
        #1;
    endtask

    task automatic begin_packet(input integer size);
        if (!command_ready || b_pending || r_pending || write_left != 0)
            $fatal(1,"Start requested while previous packet still owns storage");
        seed++;
        advertised_bytes = size;
        aw_count = 0;
        b_count = 0;
        write_words = 0;
        read_words = 0;
        ar_count = 0;
        out_words = 0;
        for (integer i=0; i<CAPACITY_BYTES; ++i) memory[i] = GUARD;
        command_bytes = size;
        command_tag = 32'h6789_abcd + seed;
        command_pts = 64'h0102_0334_0506_0728 + 64'(seed);
        command_valid = 1;
        tick();
        command_valid = 0;
    endtask

    task automatic send_word(input integer offset, input bit invalid_tail = 0);
        in_valid = 1;
        in_last = advertised_bytes <= offset + 32;
        in_keep = invalid_tail ? 32'h2 : expected_keep(advertised_bytes-offset);
        for (integer i=0; i<32; ++i) in_data[i*8 +: 8] = payload_byte(offset+i);
        while (!in_ready) tick();
        tick();
        in_valid = 0;
    endtask

    task automatic retire(input bit bad);
        while (!completion_valid) tick();
        if (completion_error !== bad) $fatal(1,"Unexpected packet status");
        completion_ready = 1;
        tick();
        completion_ready = 0;
        if (!command_ready) $fatal(1,"Packet did not retire");
    endtask

    task automatic successful_packet(input integer size);
        integer expected_aw, expected_ar, offset;
        begin_packet(size);
        for (integer i=0; i<size; i+=32) begin
            repeat ((i/32+seed) % 3) tick();
            send_word(i);
        end
        while (!packet_valid) tick();
        expected_aw = 0;
        offset = 0;
        while (offset < size) begin
            expected_aw++;
            offset += 32 * burst_words(offset, size);
        end
        if (aw_count != expected_aw || b_count != expected_aw || write_words != (size+31)/32 ||
            packet_bytes != size || packet_tag != command_tag || packet_pts != command_pts)
            $fatal(1,"Wrong packet metadata, burst count, or final response count");
        packet_ready = 1;
        tick();
        packet_ready = 0;
        expected_ar = 0;
        offset = 0;
        while (offset < size) begin
            expected_ar++;
            offset += 32 * burst_words(offset, size, READ_BURST_BEATS);
        end
        while (out_words*32 < size) begin
            while (!out_valid) tick();
            offset = out_words*32;
            repeat ((out_words+seed) % 4) tick();
            if (out_keep !== expected_keep(size-offset) || out_last !== (size <= offset+32))
                $fatal(1,"Incorrect read tail");
            for (integer i=0; i<32 && offset+i < size; ++i)
                if (out_data[i*8 +: 8] !== payload_byte(offset+i))
                    $fatal(1,"Readback incorrect at %0d",offset+i);
            out_ready = 1;
            tick();
            out_ready = 0;
            out_words++;
        end
        for (integer i=size; i<CAPACITY_BYTES; ++i)
            if (memory[i] !== GUARD) $fatal(1,"Tail strobe changed guard byte %0d",i);
        if (ar_count != expected_ar || read_words != (size+31)/32)
            $fatal(1,"Incorrect number of packet reread transactions or beats");
        retire(0);
        passed++;
    endtask

    task automatic test_read_failure(input integer kind);
        integer size;
        size = 32*READ_BURST_BEATS + 65;
        begin_packet(size);
        for (integer i=0; i<size; i+=32) send_word(i);
        while (!packet_valid) tick();
        read_fault_at = kind == 0 ? 1 : -1;
        bad_early_last = kind == 1;
        bad_late_last = kind == 2;
        packet_ready = 1;
        tick();
        packet_ready = 0;
        while (!out_valid) tick();
        if (out_keep !== 0 || r_pending ||
            read_words != (kind == 1 ? 1 : READ_BURST_BEATS + (kind == 2 ? 2 : 0)))
            $fatal(1,"Errored or malformed burst released data before drain");
        out_ready = 1;
        tick();
        out_ready = 0;
        retire(1);
        read_fault_at = -1;
        bad_early_last = 0;
        bad_late_last = 0;
        passed++;
    endtask

    task automatic abort_read(input bit before_ar);
        begin_packet(257);
        for (integer i=0; i<257; i+=32) send_word(i);
        while (!packet_valid) tick();
        hold_ar = before_ar;
        packet_ready = 1;
        tick();
        packet_ready = 0;
        if (!before_ar) begin
            while (read_words == 0) tick();
            hold_r = 1;
        end
        pulse_abort();
        repeat (3) tick();
        if (command_ready || out_valid || (before_ar ? !arvalid : !rready))
            $fatal(1,"Abort discarded an advertised or accepted read");
        hold_ar = 0;
        hold_r = 0;
        wait_quiet();
        if (ar_count != 1 || read_words != burst_words(0, 257, READ_BURST_BEATS))
            $fatal(1,"Abort reread failed to drain exactly one burst");
        passed++;
    endtask

    task automatic pulse_abort;
        abort = 1;
        tick();
        abort = 0;
    endtask
    task automatic wait_quiet;
        while (!command_ready) begin
            if (packet_valid || completion_valid || in_ready)
                $fatal(1,"Abort leaked data or accepted new input before drain");
            tick();
        end
        if (b_pending || r_pending || write_left != 0 || b_count != aw_count)
            $fatal(1,"Released ownership before outstanding AXI was acknowledged");
    endtask

    task automatic owned_abort(input integer phase);
        integer first_words;
        begin_packet(161);
        first_words = burst_words(0, 161);
        hold_aw = phase == 0;
        hold_b = phase == 2;
        for (integer i=0; i<first_words; ++i) send_word(32*i);
        case (phase)
            0: begin
                while (!awvalid) tick();
                pulse_abort();
                repeat (3) tick();
                if (!awvalid || command_ready) $fatal(1,"Lost advertised AW on abort");
                hold_aw = 0;
            end
            1: begin
                while (write_words < (first_words > 1 ? 1 : 0) || !wvalid) tick();
                hold_w = 1;
                pulse_abort();
                repeat (3) tick();
                if (!wvalid || command_ready) $fatal(1,"Discarded accepted W ownership on abort");
                hold_w = 0;
            end
            2: begin
                while (!bready) tick();
                pulse_abort();
                repeat (3) tick();
                if (!bready || command_ready) $fatal(1,"Discarded B ownership on abort");
                hold_b = 0;
            end
        endcase
        wait_quiet();
        if (aw_count != 1 || b_count != 1 || write_words != first_words)
            $fatal(1,"Aborted offered burst did not drain exactly once");
        passed++;
    endtask

    initial begin
        rst = 1; abort = 0; command_valid = 0; command_bytes = 0; command_tag = 0; command_pts = 0;
        in_valid = 0; in_data = 0; in_last = 0; in_keep = 0;
        packet_ready = 0; out_ready = 0; completion_ready = 0;
        seed = 0; advertised_bytes = 0; hold_aw = 0; hold_w = 0; hold_b = 0;
        fail_write = 0; fail_read = 0; passed = 0;
        hold_ar = 0; hold_r = 0; read_fault_at = -1; bad_early_last = 0; bad_late_last = 0;
        repeat (3) tick();
        rst = 0;
        tick();

        successful_packet(1);
        successful_packet(32);
        successful_packet(33);
        successful_packet(63);
        successful_packet(65);
        successful_packet(97);
        successful_packet(127);
        successful_packet(128);
        successful_packet(129);
        successful_packet(4141);
        successful_packet(CAPACITY_BYTES);

        begin_packet(33);
        send_word(0);
        send_word(32, 1);
        retire(1);
        passed++;

        begin_packet(257);
        fail_write = 1;
        for (integer i=0; i<257; i+=32) send_word(i);
        retire(1);
        fail_write = 0;
        if (aw_count != 1 || b_count != 1) $fatal(1,"Errored B leaked subsequent writes");
        passed++;

        begin_packet(33);
        send_word(0);
        send_word(32);
        while (!packet_valid) tick();
        fail_read = 1;
        packet_ready = 1;
        tick();
        packet_ready = 0;
        while (!out_valid) tick();
        if (out_keep !== 0) $fatal(1,"Errored R data lacked invalid-beat marker");
        out_ready = 1;
        tick();
        out_ready = 0;
        retire(1);
        fail_read = 0;
        passed++;

        begin_packet(0);
        retire(1);
        passed++;
        begin_packet(CAPACITY_BYTES+1);
        send_word(CAPACITY_BYTES & ~31);
        retire(1);
        if (aw_count != 0) $fatal(1,"Oversized request wrote DDR");
        passed++;

        if (WRITE_BURST_BEATS == 4 && PAGE_OFFSET != 4064) begin
            begin_packet(161);
            send_word(0);
            if (awvalid) $fatal(1,"Incomplete burst advertised prematurely");
            pulse_abort();
            wait_quiet();
            if (aw_count != 0 || b_count != 0) $fatal(1,"Unadvertised abort reached DDR");
            passed++;
        end
        owned_abort(0);
        owned_abort(1);
        owned_abort(2);
        if (READ_BURST_BEATS > 1 && PAGE_OFFSET == 0) begin
            for (integer test_case=0; test_case<3; test_case++) test_read_failure(test_case);
            abort_read(0);
            abort_read(1);
        end
        successful_packet(153);
        if (page_cuts == 0 || aw_stalls == 0 || w_stalls == 0 || b_waits == 0)
            $fatal(1,"Incomplete boundary or stall coverage");
        $display("PACKET_REREAD_UNIT_PASS write=%0d read=%0d offset=%0d cases=%0d",
                 WRITE_BURST_BEATS, READ_BURST_BEATS, PAGE_OFFSET, passed);
        $finish;
    end
    initial begin
        #2_000_000;
        $fatal(1,"Packet-store simulation timeout");
    end
endmodule
