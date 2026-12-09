`timescale 1ns/1ps

module compressed_input_slots_tb;
    localparam logic [63:0] BASE = 64'h8000_0000;
    localparam logic [63:0] STRIDE = 4096;
    localparam int BYTES = 101;
    localparam int BEATS = (BYTES + 31) / 32;

    logic clk = 0;
    always #5 clk = ~clk;
    logic reset = 1, quiesce = 0, storage_idle, read_fault;
    logic fill_valid = 0, fill_slot = 0, fill_ready;
    logic [31:0] fill_bytes = BYTES;
    logic fill_beat_valid = 0, fill_beat_last, fill_beat_ready;
    logic [255:0] fill_beat_data;
    logic [31:0] fill_beat_keep;
    logic fill_done, fill_done_slot, fill_done_ready = 1;
    logic [7:0] fill_status;
    logic source_open_valid = 0, source_open_slot = 0, source_open_ready;
    logic [31:0] source_open_bytes = BYTES;
    logic source_valid, source_slot, source_last, source_ready = 0;
    logic [287:0] source_data;
    logic arvalid, arready, rvalid, rready, rlast;
    logic [63:0] araddr;
    logic [7:0] arlen;
    wire [2:0] arsize, awsize;
    wire [1:0] arburst, awburst;
    logic [255:0] rdata;
    logic [1:0] rresp;
    logic awvalid, awready, wvalid, wready, wlast, bvalid, bready;
    logic [63:0] awaddr;
    logic [7:0] awlen;
    logic [255:0] wdata;
    logic [31:0] wstrb;
    logic [1:0] bresp = 0;

    compressed_input_slots #(
        .BASE(BASE), .SLOT_STRIDE(STRIDE), .CAPACITY_BEATS(16),
        .INPUT_WRITE_BURST_BEATS(4), .INPUT_READ_BURST_BEATS(4), .SOURCE_WIDTH(288)
    ) dut (.*);

    logic [255:0] memory [2][BEATS];
    logic fail_read = 0, hold_read = 0, pending_write, pending_read;
    logic write_slot, read_slot;
    int write_beat, read_beat;

    function automatic logic [255:0] payload(input bit slot, input int beat);
        return {8{32'h1234_5678 + 32'(4*int'(slot) + beat)}};
    endfunction

    function automatic logic [31:0] keep(input int beat);
        return beat == BEATS-1 ? (32'h1 << (BYTES % 32))-1 : '1;
    endfunction

    assign awready = !pending_write && !bvalid;
    assign wready = pending_write;
    assign arready = !pending_read;
    assign rvalid = pending_read && !hold_read;
    assign rlast = read_beat == BEATS-1;
    assign rdata = memory[read_slot][read_beat];
    assign rresp = fail_read && read_beat == 1 ? 2'b10 : 2'b00;

    always @(posedge clk) begin
        if (reset) begin
            pending_write <= 0;
            pending_read <= 0;
            bvalid <= 0;
        end else begin
            if (awvalid && awready) begin
                if ((awaddr != BASE && awaddr != BASE+STRIDE) || int'(awlen)+1 != BEATS)
                    $fatal(1, "Unexpected write address or burst length");
                pending_write <= 1;
                write_slot <= awaddr == BASE+STRIDE;
                write_beat <= 0;
            end
            if (wvalid && wready) begin
                if (wstrb !== keep(write_beat) || wlast !== (write_beat == BEATS-1))
                    $fatal(1, "Incorrect write tail");
                memory[write_slot][write_beat] <= wdata;
                write_beat <= write_beat+1;
                if (wlast) begin
                    pending_write <= 0;
                    bvalid <= 1;
                end
            end
            if (bvalid && bready)
                bvalid <= 0;
            if (arvalid && arready) begin
                if ((araddr != BASE && araddr != BASE+STRIDE) || int'(arlen)+1 != BEATS)
                    $fatal(1, "Unexpected read address or burst length");
                pending_read <= 1;
                read_slot <= araddr == BASE+STRIDE;
                read_beat <= 0;
            end
            if (rvalid && rready) begin
                read_beat <= read_beat+1;
                if (rlast)
                    pending_read <= 0;
            end
        end
    end

    task automatic tick;
        @(posedge clk);
        #1;
    endtask

    task automatic admit_fill(input bit slot);
        fill_bytes = BYTES;
        fill_slot = slot;
        fill_valid = 1;
        #1;
        while (!fill_ready) tick();
        tick();
        fill_valid = 0;
        fill_slot = !slot;
        fill_bytes = 1;
        #1;
        if (fill_ready || fill_beat_ready)
            $fatal(1, "Fill command must reserve its slot before launch");
    endtask

    task automatic fill(input bit slot);
        admit_fill(slot);
        for (int beat = 0; beat < BEATS; beat++) begin
            fill_beat_data = payload(slot, beat);
            fill_beat_keep = keep(beat);
            fill_beat_last = beat == BEATS-1;
            fill_beat_valid = 1;
            #1;
            while (!fill_beat_ready) tick();
            tick();
        end
        fill_beat_valid = 0;
        while (!fill_done) tick();
        if (fill_status != 0 || fill_done_slot != slot)
            $fatal(1, "Wrong fill result for slot %0d", slot);
        tick();
    endtask

    task automatic open(input bit slot);
        source_open_slot = slot;
        source_open_valid = 1;
        #1;
        while (!source_open_ready) tick();
        tick();
        source_open_valid = 0;
    endtask

    task automatic check_beat(input bit slot, input int beat);
        if (!source_valid || source_data !== {keep(beat), payload(slot, beat)} ||
            source_slot !== slot || source_last !== (beat == BEATS-1))
            $fatal(1, "Wrong packed output at slot %0d beat %0d", slot, beat);
    endtask

    task automatic drain(input bit slot);
        while (!source_valid) tick();
        repeat (6) begin
            check_beat(slot, 0);
            tick();
        end
        source_ready = 1;
        for (int beat = 0; beat < BEATS; beat++) begin
            check_beat(slot, beat);
            tick();
        end
        if (source_valid || read_fault)
            $fatal(1, "Extra packed output or invalid fault");
        source_ready = 0;
    endtask

    initial begin
        repeat (3) tick();
        reset = 0;
        tick();
        admit_fill(0);
        quiesce = 1;
        tick();
        if (!storage_idle || awvalid || fill_done)
            $fatal(1, "Quiesce did not cancel pending fill command");
        quiesce = 0;
        admit_fill(1);
        reset = 1;
        tick();
        reset = 0;
        tick();
        if (!storage_idle || awvalid || fill_done)
            $fatal(1, "Reset did not cancel pending fill command");

        fill(1);
        open(1);
        fill(0);
        drain(1);
        open(0);
        drain(0);

        fill(1);
        fail_read = 1;
        open(1);
        while (!read_fault) begin
            if (source_valid) $fatal(1, "Leaked errored DDR data");
            tick();
        end
        quiesce = 1;
        while (!storage_idle || read_fault) tick();
        quiesce = 0;
        fail_read = 0;

        fill(0);
        open(0);
        repeat (20) tick();
        check_beat(0, 0);
        quiesce = 1;
        tick();
        while (!storage_idle) tick();
        quiesce = 0;
        if (source_valid || read_fault)
            $fatal(1, "Quiesce left data or fault pending");

        fill(1);
        hold_read = 1;
        open(1);
        while (!pending_read) tick();
        quiesce = 1;
        repeat (5) begin
            if (storage_idle) $fatal(1, "Quiesce discarded accepted AXI work");
            tick();
        end
        hold_read = 0;
        while (!storage_idle) tick();
        quiesce = 0;

        fill(1);
        open(1);
        drain(1);
        $display("COMPRESSED_INPUT_SLOTS_PASS");
        $finish;
    end

    initial begin
        #20000;
        $fatal(1, "Timed out waiting for compressed slot progress");
    end
endmodule
