`timescale 1ns/1ps
module bar_completion_tb;
    logic clk = 0;
    always #2 clk = ~clk;

    logic reset = 1, link_up = 1, bus_master = 1, config_valid = 1;
    logic [15:0] requester_id = 16'h0100;
    logic rx_valid = 0, rx_sop = 0, rx_eop = 0, rx_error = 0;
    logic [7:0] rx_bar = 0;
    logic [255:0] rx_data = 0;
    logic tx_ready = 1, block_legacy_dma = 0;
    wire [1:0] tx_valid, tx_sop, tx_eop, mailbox_write, legacy_dma_idle;
    wire [255:0] tx_data[2];
    wire [1:0] tx_empty[2];
    wire [11:0] mailbox_address[2];
    wire [31:0] mailbox_writedata[2], mailbox_readdata[2];
    int ticks = 0, offers = 0, issued = 0, replacements = 0, rejected_while_pending = 0;
    int stalled = 0, sg_beats = 0, sg_deferred = 0, posted = 0, flushes = 0, config_paused = 0;
    int seen[2][4];
    logic [31:0] external_counter = 0;
    logic [31:0] external_argument[2];

    for (genvar unit_id = 0; unit_id < 2; unit_id++) begin : external_bar
        always @(posedge clk) begin
            if (reset || !link_up)
                external_argument[unit_id] <= 32'd0;
            else if (mailbox_write[unit_id])
                external_argument[unit_id] <= mailbox_writedata[unit_id];
        end
        // Use a different value on each cycle and address. This checks that a
        // stalled completion cannot read back data from a later request.
        assign mailbox_readdata[unit_id] = {mailbox_address[unit_id], external_counter[19:0]} ^
                                           external_argument[unit_id] ^ 32'hb39e4000;
    end
    always @(posedge clk)
        external_counter <= external_counter + 1;

    hawkeye_native_dma_mailbox_reference reference (
        .tx_valid(tx_valid[0]), .tx_data(tx_data[0]), .tx_empty(tx_empty[0]),
        .tx_sop(tx_sop[0]), .tx_eop(tx_eop[0]), .legacy_dma_idle(legacy_dma_idle[0]),
        .mailbox_address(mailbox_address[0]), .mailbox_write(mailbox_write[0]),
        .mailbox_writedata(mailbox_writedata[0]), .mailbox_readdata(mailbox_readdata[0]), .*
    );
    hawkeye_native_dma_mailbox trial (
        .tx_valid(tx_valid[1]), .tx_data(tx_data[1]), .tx_empty(tx_empty[1]),
        .tx_sop(tx_sop[1]), .tx_eop(tx_eop[1]), .legacy_dma_idle(legacy_dma_idle[1]),
        .mailbox_address(mailbox_address[1]), .mailbox_write(mailbox_write[1]),
        .mailbox_writedata(mailbox_writedata[1]), .mailbox_readdata(mailbox_readdata[1]), .*
    );

    logic expected_pending = 0;
    logic [31:0] expected_external;
    logic expected_external_valid = 0;
    always @(posedge clk) begin : compare
        int region;
        if (reset || !link_up) begin
            if (expected_pending) flushes++;
            expected_pending = 0;
            expected_external_valid = 0;
        end else begin
            if (reference.sg_issue) sg_beats++;
            if (reference.sg_pending && !reference.sg_sop && reference.completion_pending) sg_deferred++;
            if (reference.completion_pending && !config_valid) config_paused++;
            if (mailbox_write[0]) posted++;
            if (reference.completion_offer && !tx_ready) stalled++;
            if (reference.completion_issue) begin
                issued++;
                expected_pending = 0;
            end
            if (reference.bar_read && (!reference.completion_pending || reference.completion_issue)) begin
                offers++;
                if (reference.completion_issue) replacements++;
                region = reference.offset[11] ? 3 : reference.offset >= 12'h480 && reference.offset < 12'h500 ? 2 :
                         reference.offset >= 12'h400 && reference.offset < 12'h480 ? 1 : 0;
                seen[reference.dw0[29]][region]++;
                expected_pending = 1;
                expected_external_valid = region != 0;
                expected_external = mailbox_readdata[0];
            end else if (reference.bar_read) begin
                rejected_while_pending++;
            end
        end
        #0.1;
        ticks++;
        if ({tx_valid[0], tx_sop[0], tx_eop[0], tx_empty[0], tx_data[0], legacy_dma_idle[0],
             mailbox_write[0], mailbox_address[0], mailbox_writedata[0]} !==
            {tx_valid[1], tx_sop[1], tx_eop[1], tx_empty[1], tx_data[1], legacy_dma_idle[1],
             mailbox_write[1], mailbox_address[1], mailbox_writedata[1]})
            $fatal(1, "External BAR or SG interface mismatch at tick %0d", ticks);
        if (reference.completion_pending !== expected_pending || trial.completion_pending !== expected_pending)
            $fatal(1, "Completion admission or clearing changed at tick %0d", ticks);
        if (trial.completion_pending &&
            {trial.completion_address, trial.completion_tag, trial.completion_requester,
             trial.completion_is_mailbox ? trial.completion_mailbox_data : trial.completion_local_data} !==
            {reference.completion_address, reference.completion_tag, reference.completion_requester,
             reference.completion_data})
            $fatal(1, "Admitted response snapshot changed at tick %0d", ticks);
        if (expected_pending && expected_external_valid && trial.completion_mailbox_data !== expected_external)
            $fatal(1, "Mailbox completion did not retain the sampled data at tick %0d", ticks);
        if (reference.scatter.state !== trial.scatter.state || reference.scatter.beat !== trial.scatter.beat ||
            reference.scatter.completed !== trial.scatter.completed)
            $fatal(1, "Scatter request or packet boundary diverged at tick %0d", ticks);
    end

    int packet_count = 0;
    task automatic send(input logic [11:0] address, input bit wide, input bit write_data = 0,
                        input logic [31:0] payload = 0, input int fault = 0);
        @(negedge clk);
        packet_count++;
        rx_data = '0;
        rx_data[31:0] = 32'h1 | (wide ? 32'h20000000 : 0) | (write_data ? 32'h40000000 : 0);
        if (fault == 2) rx_data[1:0] = 2;
        if (fault == 3) rx_data[14] = 1;
        rx_data[63:32] = {16'h9876, 8'(packet_count), fault == 4 ? 8'h0e : 8'h0f};
        rx_data[95:64] = {20'h0, wide ? 12'had0 : address};
        rx_data[127:96] = {20'h0, wide ? address : 12'had8};
        rx_data[159:128] = payload;
        rx_valid = 1;
        rx_sop = fault != 5;
        rx_eop = fault != 6;
        rx_error = fault == 7;
        rx_bar = fault == 1 ? 8'h2 : 8'h1;
    endtask

    task automatic idle(input int count = 1);
        @(negedge clk);
        rx_valid = 0;
        repeat (count) @(negedge clk);
    endtask

    task automatic hold_one(input logic [11:0] address, input bit wide);
        tx_ready = 0;
        send(address, wide);
        idle(3);
        if (!reference.completion_pending)
            $fatal(1, "Expected a held BAR completion");
    endtask

    task automatic start_sg(input bit wide);
        send(12'h100, wide, 1, 32'h00100000);
        send(12'h108, !wide, 1, 32'd0);
        send(12'h110, wide, 1, 32'h00001000);
        send(12'h118, !wide, 1, 32'd0);
        send(12'h120, wide, 1, 32'h00900000);
        send(12'h128, !wide, 1, 32'd0);
        send(12'h130, wide, 1, 32'h1234abcd);
        send(12'h138, !wide, 1, 32'h00010001);
        idle(1);
    endtask

    initial begin
        for (int format = 0; format < 2; format++)
            for (int region = 0; region < 4; region++)
                seen[format][region] = 0;
        idle(4);
        reset = 0;
        send(12'h010, 0, 1, 32'h89abcdef);
        send(12'h018, 1, 1, 32'h12345678);
        send(12'h020, 0, 1, 32'h22446688);
        send(12'h808, 1, 1, 32'h5522aa77);
        send(12'h410, 0, 1, 32'hfeed1111);
        send(12'h4e8, 1, 1, 32'h61844555);
        for (int format = 0; format < 2; format++)
            for (int offset_index = 0; offset_index < 512; offset_index++)
                send(12'(offset_index * 8), 1'(format));
        idle(3);

        for (int bad = 1; bad <= 7; bad++)
            send(12'h4e0, 1'(bad), 0, 0, bad);
        send(12'h4e1, 0);
        idle(3);

        hold_one(12'h408, 0);
        send(12'h808, 1);
        send(12'h018, 0);
        send(12'h4e0, 1, 1, 32'hafeaabba);
        idle(3);
        config_valid = 0;
        idle(5);
        config_valid = 1;
        tx_ready = 1;
        send(12'h800, 1);
        send(12'h490, 0);
        send(12'h020, 1);
        idle(5);

        hold_one(12'h820, 1);
        link_up = 0;
        idle(5);
        link_up = 1;
        tx_ready = 1;
        send(12'h000, 0);
        idle(4);
        hold_one(12'h4e0, 0);
        reset = 1;
        idle(4);
        reset = 0;
        tx_ready = 1;
        send(12'h400, 1);
        idle(4);

        block_legacy_dma = 1;
        send(12'h020, 0, 1, 32'h0f0fcaca);
        send(12'h800, 1);
        send(12'h4f8, 0);
        idle(5);
        block_legacy_dma = 0;
        start_sg(1);
        wait (reference.sg_pending && !reference.sg_sop);
        send(12'h490, 1);
        tx_ready = 0;
        idle(4);
        tx_ready = 1;
        repeat (12) begin
            send(12'h150, 0);
            send(12'h4d8, 1);
            idle(2);
        end
        idle(210);
        send(12'h140, 0);
        send(12'h150, 1);
        idle(5);

        if (seen[0][0] < 220 || seen[1][0] < 220 ||
            seen[0][1] < 16 || seen[1][1] < 16 || seen[0][2] < 16 || seen[1][2] < 16 ||
            seen[0][3] < 256 || seen[1][3] < 256 || offers < 1024 || issued < 1024 ||
            replacements < 1010 || rejected_while_pending < 2 || stalled < 10 || sg_beats < 161 ||
            sg_deferred < 1 || posted < 4 || flushes != 2 || config_paused < 4)
            $fatal(1, "Required coverage missing: offers=%0d issued=%0d replaced=%0d rejected=%0d stalled=%0d sg=%0d deferred=%0d posted=%0d flush=%0d cfg=%0d",
                   offers, issued, replacements, rejected_while_pending, stalled, sg_beats, sg_deferred,
                   posted, flushes, config_paused);
        $display("BAR_COMPLETION_DIFF_PASS cycles=%0d offered=%0d completions=%0d replacements=%0d full_rejects=%0d stalled=%0d sg_beats=%0d sg_deferred=%0d posted=%0d reset_flushes=%0d config_paused=%0d",
                 ticks, offers, issued, replacements, rejected_while_pending, stalled, sg_beats,
                 sg_deferred, posted, flushes, config_paused);
        $display("BAR_COMPLETION_FORMATS local_3dw=%0d h2c_3dw=%0d c2h_3dw=%0d pio_3dw=%0d local_4dw=%0d h2c_4dw=%0d c2h_4dw=%0d pio_4dw=%0d",
                 seen[0][0], seen[0][1], seen[0][2], seen[0][3], seen[1][0], seen[1][1], seen[1][2], seen[1][3]);
        $finish;
    end
    initial begin
        #100000;
        $fatal(1, "BAR completion differential test timed out");
    end
endmodule
