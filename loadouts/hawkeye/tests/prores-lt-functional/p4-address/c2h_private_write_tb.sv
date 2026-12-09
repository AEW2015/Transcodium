`timescale 1ns/1ps
module c2h_private_write_tb;
    import hawkeye_mem_pkg::*;

    localparam logic [63:0] HOST = 64'h0000_0001_0123_0000;
    localparam logic [63:0] SOURCE = 64'h4150_0000;
    localparam logic [31:0] MARKER = 32'h8ad0_b9f3;
    localparam logic [6:0] READ_ID = 7'h7d;

    typedef struct packed {
        logic cmd_ready, lease_held, mem_bank;
        mem_request_t mem;
        logic tx_valid, tx_sop, tx_eop, tx_offer;
        logic [1:0] tx_empty;
        logic [255:0] tx_tlp;
        logic done_valid, quarantine;
        logic [2:0] status;
    } outputs_t;

    logic clk = 0, reset_request_n = 0, link_up = 1, raw_link = 1;
    wire reset_n = reset_request_n && link_up;
    logic bus_master = 1, cmd_valid = 0, lease_granted = 0, done_ready = 0;
    logic tx_allow = 1, patterned_stall = 1;
    logic [31:0] lease_length = 0, cmd_host_span = 0;
    mem_response_t response = '0;
    outputs_t control, changed;
    int compared_cycles = 0, completed_transfers = 0, faults = 0, aborted_transfers = 0;
    int extent, seed, posted_bytes, packets, markers;
    int maximum_burst = 0, return_beats = 0, posted_total = 0, stalled_offers = 0;
    int held_reset_responses = 0;
    bit recovery_gate = 0;

    always #2 clk = !clk;
    always @(posedge clk) link_up <= raw_link;
    wire tx_issue = control.tx_valid && tx_allow && (!patterned_stall || compared_cycles % 7 > 2);

`define C2H_PORTS(out) \
    .clk, .reset_n, .link_up, .bus_master, .config_valid(1'b1), .requester_id(16'h0200), \
    .cmd_valid, .lease_granted, .lease_bank(1'b1), .lease_slot(1'b1), .lease_length, \
    .cmd_ready(out.cmd_ready), .lease_held(out.lease_held), .cmd_host_base(HOST), \
    .cmd_host_span, .cmd_marker(MARKER), .mem_bank(out.mem_bank), .mem_request(out.mem), \
    .mem_response(response), .tx_valid(out.tx_valid), .tx_sop(out.tx_sop), .tx_eop(out.tx_eop), \
    .tx_offer(out.tx_offer), .tx_issue, .tx_empty(out.tx_empty), .tx_tlp(out.tx_tlp), \
    .done_valid(out.done_valid), .quarantine(out.quarantine), .done_ready, .status(out.status)

    hawkeye_dma_c2h #(.DUAL_SLOT(1), .WATCHDOG_LIMIT(128)) original (`C2H_PORTS(control));
    c2h_private_write_candidate #(.DUAL_SLOT(1), .WATCHDOG_LIMIT(128)) candidate (`C2H_PORTS(changed));
`undef C2H_PORTS

    function automatic logic [7:0] sample(input int offset);
        return 8'(seed * 47 + offset * 53 + (offset >> 4));
    endfunction

    always @(posedge clk) begin : compare_public
        int remaining, num_bytes, words;
        logic [127:0] bytes;
        logic [3:0] valid_tail, first_be, last_be;
        if (control !== changed) $fatal(1, "public engine outputs changed at cycle %0d", compared_cycles);
        compared_cycles <= compared_cycles + 1;
        if (recovery_gate && (control.tx_offer || control.tx_valid || control.mem.arvalid || control.lease_held))
            $fatal(1, "reset leaked pending payload or a prior lease");
        if (control.tx_valid) begin
            if (!tx_issue) stalled_offers <= stalled_offers + 1;
            num_bytes = 0;
            bytes = control.tx_tlp[255:128];
            if (posted_bytes == extent) begin
                if (markers != 0 || !control.tx_sop || !control.tx_eop || control.tx_empty != 1 ||
                    control.tx_tlp[159:0] !== {MARKER, 32'(HOST + 64'((extent + 31) & ~31)),
                        32'((HOST + 64'((extent + 31) & ~31)) >> 32), 16'h0200, 8'd0, 8'h0f, 32'h60000001})
                    $fatal(1, "marker published before data or with incorrect payload");
                if (tx_issue) markers <= markers + 1;
            end else begin
                remaining = extent - posted_bytes;
                if (control.tx_sop) begin
                    if ((posted_bytes & 31) != 0) $fatal(1, "unexpected SOP inside a chunk");
                    words = ((remaining > 32 ? 32 : remaining) + 3) / 4;
                    valid_tail = remaining > 32 || remaining % 4 == 0 ? 4'hf : 4'((1 << (remaining % 4)) - 1);
                    first_be = words == 1 ? valid_tail : 4'hf;
                    last_be = words == 1 ? 4'h0 : valid_tail;
                    if (control.tx_eop != (remaining <= 16) || control.tx_empty != (words <= 2 ? 2'd1 : 2'd0) ||
                        control.tx_tlp[127:0] !== {32'(HOST + 64'(posted_bytes)), 32'((HOST + 64'(posted_bytes)) >> 32),
                            16'h0200, 8'd0, last_be, first_be, 8'h60, 20'b0, 4'(words)})
                        $fatal(1, "malformed or out-of-order payload header at byte %0d", posted_bytes);
                    if (tx_issue) packets <= packets + 1;
                end else begin
                    bytes = control.tx_tlp[127:0];
                    if ((posted_bytes & 31) != 16 || !control.tx_eop ||
                        control.tx_empty != (remaining <= 8 ? 2'd3 : 2'd2))
                        $fatal(1, "incorrect payload continuation at byte %0d", posted_bytes);
                end
                num_bytes = remaining > 16 ? 16 : remaining;
                for (int lane = 0; lane < 16; lane++)
                    if (bytes[lane*8 +: 8] !== (lane < num_bytes ? sample(posted_bytes + lane) : 8'h00))
                        $fatal(1, "stale payload or padding at byte %0d, seed %0d", posted_bytes + lane, seed);
                if (tx_issue) begin
                    posted_bytes <= posted_bytes + num_bytes;
                    posted_total <= posted_total + num_bytes;
                end
            end
        end
    end

    task automatic quiet_reset;
        reset_request_n = 0;
        raw_link = 1;
        bus_master = 1;
        response = '0;
        cmd_valid = 0;
        lease_granted = 0;
        done_ready = 0;
        recovery_gate = 1;
        repeat (3) @(negedge clk);
        reset_request_n = 1;
        repeat (3) @(negedge clk);
        recovery_gate = 0;
    endtask

    task automatic start(input int length, generation);
        if (control.tx_valid || control.lease_held || control.done_valid) $fatal(1, "lease was not idle");
        extent = length;
        seed = generation;
        lease_length = 32'(length);
        cmd_host_span = 32'(((length + 31) & ~31) + 4);
        posted_bytes = 0;
        packets = 0;
        markers = 0;
        lease_granted = 1;
        cmd_valid = 1;
        @(negedge clk);
        cmd_valid = 0;
        if (!control.lease_held || control.cmd_ready || !control.mem_bank) $fatal(1, "command did not acquire its lease");
    endtask

    task automatic address(input int offset, beats);
        while (!control.mem.arvalid) @(negedge clk);
        repeat (3) begin
            if (!control.mem.arvalid || control.mem.araddr != SOURCE + 64'(offset) ||
                control.mem.arid != READ_ID || int'(control.mem.arlen) + 1 != beats)
                $fatal(1, "incorrect or unstable AR");
            @(negedge clk);
        end
        response.arready = 1;
        @(negedge clk);
        response.arready = 0;
        if (beats > maximum_burst) maximum_burst = beats;
    endtask

    task automatic beat(input int offset, input bit last, input logic [6:0] id = READ_ID);
        response.rvalid = 1;
        response.rlast = last;
        response.rid = id;
        for (int lane = 0; lane < 32; lane++) response.rdata[lane*8 +: 8] = sample(offset + lane);
        #0.1;
        while (!control.mem.rready) @(negedge clk);
        @(negedge clk);
        response.rvalid = 0;
        return_beats++;
    endtask

    task automatic success(input int length, generation);
        start(length, generation);
        for (int offset = 0; offset < length; offset += 512) begin
            automatic int beats = (length - offset + 31) / 32;
            if (beats > 16) beats = 16;
            address(offset, beats);
            for (int slot = 0; slot < beats; slot++) beat(offset + slot * 32, slot == beats - 1);
        end
        while (!control.done_valid) @(negedge clk);
        repeat (3) begin
            if (control.status != 0 || control.quarantine || !control.done_valid || !control.lease_held ||
                control.tx_valid || posted_bytes != length || packets != (length + 31) / 32 || markers != 1)
                $fatal(1, "data, marker, ownership, or completion mismatch");
            @(negedge clk);
        end
        done_ready = 1;
        @(negedge clk);
        done_ready = 0;
        completed_transfers++;
    endtask

    task automatic expect_quarantine(input logic [2:0] status);
        while (!control.done_valid) @(negedge clk);
        if (control.status != status || !control.quarantine || posted_bytes != 0 || markers != 0)
            $fatal(1, "fault did not quarantine the lease before publication");
        done_ready = 1;
        repeat (6) begin
            if (control.tx_offer || control.tx_valid || control.mem.arvalid || !control.lease_held || control.cmd_ready)
                $fatal(1, "quarantined payload, DDR request, or lease escaped");
            @(negedge clk);
        end
        faults++;
        quiet_reset();
    endtask

    initial begin
        @(negedge clk);
        quiet_reset();
        success(1021, 1);
        success(513, 2);

        start(513, 3);
        address(0, 16);
        beat(0, 0);
        beat(32, 0);
        if (!original.response_pending) $fatal(1, "reset case missed pending return");
        held_reset_responses++;
        aborted_transfers++;
        quiet_reset();

        start(513, 4);
        address(0, 16);
        beat(0, 0);
        beat(32, 0);
        if (!original.response_pending) $fatal(1, "link reset case missed pending return");
        raw_link = 0;
        @(negedge clk);
        if (reset_n) $fatal(1, "link loss did not assert mailbox reset");
        held_reset_responses++;
        aborted_transfers++;
        quiet_reset();

        start(31, 5);
        address(0, 1);
        beat(0, 1);
        while (posted_bytes != 16) @(negedge clk);
        tx_allow = 0;
        repeat (3) @(negedge clk);
        if (!control.tx_valid || control.tx_sop) $fatal(1, "reset case missed stalled continuation");
        aborted_transfers++;
        quiet_reset();
        tx_allow = 1;

        start(513, 6);
        address(0, 16);
        beat(0, 0);
        beat(32, 1);
        expect_quarantine(5);

        start(513, 7);
        address(0, 16);
        beat(0, 0);
        beat(32, 0, 7'h24);
        expect_quarantine(5);

        start(513, 8);
        address(0, 16);
        beat(0, 0);
        beat(32, 0);
        bus_master = 0;
        expect_quarantine(2);

        success(1, 9);
        success(63, 10);
        if (maximum_burst != 16 || held_reset_responses != 2 || posted_total != 1614 || stalled_offers < 20)
            $fatal(1, "incomplete private write test coverage");
        $display("C2H_PRIVATE_WRITE_PASS compared_cycles=%0d completed_transfers=%0d faults=%0d aborted_transfers=%0d maximum_burst=%0d return_beats=%0d posted_bytes=%0d stalled_offers=%0d resets_with_pending_return=%0d",
                 compared_cycles, completed_transfers, faults, aborted_transfers, maximum_burst, return_beats,
                 posted_total, stalled_offers, held_reset_responses);
        $finish;
    end

    initial begin
        #20_000;
        $fatal(1, "C2H directed test did not finish");
    end
endmodule
