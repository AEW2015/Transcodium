`timescale 1ns/1ps

module completion_capture_tb;
    logic clk = 0;
    always #2 clk = ~clk;
    logic reset = 1, link_up = 1, bus_master = 1, config_valid = 1;
    logic block_legacy_dma = 0, rx_valid = 0, rx_sop = 0, rx_eop = 0, rx_error = 0;
    logic [7:0] rx_bar = 0;
    logic [255:0] rx_data = 0;
    logic [15:0] requester_id = 16'h1200;
    logic tx_ready = 0;
    logic [31:0] mailbox_readdata;
    wire [1:0] tx_valid, tx_sop, tx_eop, mailbox_write, legacy_dma_idle;
    wire [255:0] tx_data[2];
    wire [1:0] tx_empty[2];
    wire [11:0] mailbox_address[2];
    wire [31:0] mailbox_writedata[2];
    int cycles = 0, accepted = 0, replaced = 0, refused = 0, stalled = 0, retired = 0, posted = 0;

`define PORTS(index) .tx_valid(tx_valid[index]), .tx_data(tx_data[index]), \
    .tx_sop(tx_sop[index]), .tx_eop(tx_eop[index]), .tx_empty(tx_empty[index]), \
    .mailbox_write(mailbox_write[index]), .mailbox_address(mailbox_address[index]), \
    .mailbox_writedata(mailbox_writedata[index]), .legacy_dma_idle(legacy_dma_idle[index]), .*
    hawkeye_native_dma_mailbox_control control (`PORTS(0));
    hawkeye_native_dma_mailbox candidate (`PORTS(1));
`undef PORTS

    always_comb mailbox_readdata = 32'h4b7d_936a ^ (32'(mailbox_address[0]) * 32'h9d) ^ (32'(cycles) << 12);

    always @(posedge clk) begin
        if (!reset && link_up) begin
            if (control.bar_read) begin
                if (!control.completion_pending || control.completion_issue) begin
                    accepted++;
                    if (control.completion_pending) replaced++;
                end else refused++;
            end
            if (control.completion_offer) begin
                if (control.completion_issue) retired++;
                else stalled++;
            end
            if (mailbox_write[0]) posted++;
        end
        #0.1;
        cycles++;
        if (tx_valid[0] !== tx_valid[1] || mailbox_write[0] !== mailbox_write[1] ||
            legacy_dma_idle[0] !== legacy_dma_idle[1] || mailbox_address[0] !== mailbox_address[1])
            $fatal(1, "mailbox controls differ at cycle %0d", cycles);
        if (mailbox_write[0] && mailbox_writedata[0] !== mailbox_writedata[1])
            $fatal(1, "posted write differs at cycle %0d", cycles);
        if (tx_valid[0] && {tx_data[0], tx_empty[0], tx_sop[0], tx_eop[0]} !==
                           {tx_data[1], tx_empty[1], tx_sop[1], tx_eop[1]})
            $fatal(1, "completion differs at cycle %0d", cycles);
    end

    task automatic offer(input int sequence_id);
        logic [11:0] address;
        logic [23:0] tag;
        bit wide, write_access;
        wide = (sequence_id % 5) < 2;
        write_access = sequence_id % 17 == 12;
        tag = 24'(sequence_id * 31 + 9);
        case (sequence_id % 6)
            0: address = 12'h000;
            1: address = 12'h150;
            2: address = 12'h808;
            3: address = 12'h468;
            4: address = 12'h400;
            default: address = 12'hff8;
        endcase
        rx_data = '0;
        rx_data[31:0] = (write_access ? 32'h40000001 : 32'h00000001) | (wide ? 32'h20000000 : 32'd0);
        rx_data[63:32] = {tag, 8'h0f};
        rx_data[95:64] = {20'd0, wide ? 12'd0 : address};
        rx_data[127:96] = {20'd0, wide ? address : 12'd0};
        rx_data[159:128] = 32'h89abcdfa ^ 32'(sequence_id);
        rx_valid = sequence_id % 11 != 8;
        rx_sop = 1;
        rx_eop = 1;
        rx_error = sequence_id % 23 == 17;
        rx_bar = sequence_id % 29 == 19 ? 8'h02 : 8'h01;
    endtask

    initial begin
        repeat (4) @(negedge clk);
        reset = 0;
        for (int item = 0; item < 1000; item++) begin
            @(negedge clk);
            reset = item == 180 || item == 700;
            link_up = item != 310 && item != 311;
            config_valid = item % 89 > 2;
            tx_ready = item % 11 < 5;
            requester_id = 16'h1200 ^ 16'(item << 3);
            offer(item);
        end
        @(negedge clk);
        rx_valid = 0;
        tx_ready = 1;
        config_valid = 1;
        repeat (6) @(negedge clk);
        if (accepted < 300 || replaced < 170 || refused < 200 || stalled < 200 || retired < 300 || posted < 25)
            $fatal(1, "insufficient traffic accepted=%0d replaced=%0d refused=%0d stalled=%0d retired=%0d posted=%0d",
                   accepted, replaced, refused, stalled, retired, posted);
        $display("P4_COMPLETION_CAPTURE_PASS cycles=%0d accepted=%0d replaced=%0d refused=%0d stalled=%0d retired=%0d posted=%0d",
                 cycles, accepted, replaced, refused, stalled, retired, posted);
        $finish;
    end
endmodule
