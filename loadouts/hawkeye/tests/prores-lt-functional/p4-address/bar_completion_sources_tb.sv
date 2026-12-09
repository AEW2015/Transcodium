`timescale 1ns/1ps

module bar_completion_sources_tb;
    logic clk = 0;
    always #2 clk = !clk;
    logic reset = 1, link_up = 1, bus_master = 1, config_valid = 1;
    logic block_legacy_dma = 0, rx_valid = 0, rx_sop = 0, rx_eop = 0, rx_error = 0;
    logic [7:0] rx_bar = 0;
    logic [255:0] rx_data = 0;
    logic [15:0] requester_id = 16'h1200;
    logic tx_ready = 0;
    logic [31:0] stimulus_epoch;
    wire [2:0] tx_valid, tx_sop, tx_eop, mailbox_write, legacy_dma_idle;
    wire [255:0] tx_data[3];
    wire [1:0] tx_empty[3];
    wire [11:0] mailbox_address[3];
    wire [31:0] mailbox_writedata[3];

    logic [2:0][31:0] mailbox_read_sources;
    logic [2:0] mailbox_read_select;
    logic [31:0] mailbox_readdata;
    logic [31:0] written_state[3] = '{32'h1dc49703, 32'h72ba011d, 32'hbc8fae70};

    function automatic int payload_source(input logic [11:0] address);
        if (address >= 12'h400 && address < 12'h480) return 1;
        if (address >= 12'h480 && address < 12'h500) return 2;
        return 0;
    endfunction

    always_comb begin
        int source;
        source = payload_source(mailbox_address[0]);
        // Each producer changes independently and responds to prior posted
        // writes. TX stall or next-address data cannot stand in for a snapshot.
        for (int n = 0; n < 3; n++)
            mailbox_read_sources[n] = written_state[n] ^ (32'(mailbox_address[0]) * (32'h9d + 19*n)) ^ (stimulus_epoch << n);
        mailbox_read_select = 3'b001 << source;
        mailbox_readdata = mailbox_read_sources[source];
    end

`define PORTS(index) .tx_valid(tx_valid[index]), .tx_data(tx_data[index]), \
    .tx_sop(tx_sop[index]), .tx_eop(tx_eop[index]), .tx_empty(tx_empty[index]), \
    .mailbox_write(mailbox_write[index]), .mailbox_address(mailbox_address[index]), \
    .mailbox_writedata(mailbox_writedata[index]), .legacy_dma_idle(legacy_dma_idle[index]), .*
    hawkeye_native_dma_mailbox_control control (`PORTS(0));
    hawkeye_native_dma_mailbox #(.SPLIT_COMPLETION_SOURCES(1'b1)) split (`PORTS(1));
    hawkeye_native_dma_mailbox defaults (`PORTS(2));
`undef PORTS

    int cycles, accepted, replaced, rejected, stalled, retired, posted, consecutive_writes;
    int local_reads, pio_reads, h2c_reads, c2h_reads, malformed, interrupted_pending, read_after_write;
    bit prior_write;

    always @(posedge clk) begin
        if (mailbox_write[0]) written_state[payload_source(mailbox_address[0])] <= mailbox_writedata[0];
        if (control.completion_pending && (reset || !link_up)) interrupted_pending++;
        if (!reset && link_up) begin
            if (control.bar_read) begin
                if (!control.completion_pending || control.completion_issue) begin
                    accepted++;
                    if (control.completion_pending) replaced++;
                    if (prior_write) read_after_write++;
                    if (!(mailbox_address[0][11] || (mailbox_address[0] >= 12'h400 && mailbox_address[0] < 12'h500)))
                        local_reads++;
                    else case (payload_source(mailbox_address[0]))
                        0: pio_reads++;
                        1: h2c_reads++;
                        2: c2h_reads++;
                        default: $fatal(1, "invalid source");
                    endcase
                end else rejected++;
            end else if (control.rx_valid_q && !control.bar_write) malformed++;
            if (control.completion_offer) begin
                if (control.completion_issue) retired++;
                else stalled++;
            end
            if (mailbox_write[0]) begin
                posted++;
                if (prior_write) consecutive_writes++;
            end
        end
        prior_write = mailbox_write[0];
        #1ps;
        cycles++;
        for (int n = 1; n < 3; n++) begin
            if ({tx_valid[n], mailbox_write[n], legacy_dma_idle[n], mailbox_address[n]} !==
                {tx_valid[0], mailbox_write[0], legacy_dma_idle[0], mailbox_address[0]})
                $fatal(1, "mailbox controls differ in variant %0d at cycle %0d", n, cycles);
            if (mailbox_write[0] && mailbox_writedata[n] !== mailbox_writedata[0])
                $fatal(1, "posted write differs in variant %0d at cycle %0d", n, cycles);
            if (tx_valid[0] && {tx_data[n], tx_empty[n], tx_sop[n], tx_eop[n]} !==
                               {tx_data[0], tx_empty[0], tx_sop[0], tx_eop[0]})
                $fatal(1, "completion differs in variant %0d at cycle %0d", n, cycles);
        end
    end

    task automatic offer(input int seq);
        logic [11:0] address;
        bit wide, write_access;
        wide = (seq % 5) < 2;
        write_access = (seq % 23) inside {5, 6, 7};
        case (seq % 12)
            0: address = 12'h000;
            1: address = 12'h150;
            2: address = 12'h808;
            3: address = 12'h468;
            4: address = 12'h400;
            5: address = 12'h498;
            6: address = 12'h4a8;
            7: address = 12'h800;
            8: address = 12'h0f8;
            9: address = 12'hff8;
            10: address = 12'h480;
            default: address = 12'h448;
        endcase
        if ((seq % 43) == 40) address[1] = 1;
        rx_data = '0;
        rx_data[31:0] = (write_access ? 32'h40000001 : 32'h00000001) | (wide ? 32'h20000000 : 32'd0);
        if ((seq % 31) == 30) rx_data[0] = 0;
        if ((seq % 37) == 36) rx_data[14] = 1;
        rx_data[63:32] = {24'(seq * 31 + 9), (seq % 41) == 39 ? 8'h0e : 8'h0f};
        rx_data[95:64] = {20'd0, wide ? 12'd0 : address};
        rx_data[127:96] = {20'd0, wide ? address : 12'd0};
        rx_data[159:128] = 32'h89abcdfa ^ 32'(seq);
        rx_valid = seq % 17 != 16;
        rx_sop = seq % 53 != 49;
        rx_eop = seq % 47 != 44;
        rx_error = seq % 29 == 23;
        rx_bar = seq % 61 == 57 ? 8'h02 : 8'h01;
    endtask

    initial begin
        repeat (4) @(negedge clk);
        reset = 0;
        for (int seq = 0; seq < 1600; seq++) begin
            @(negedge clk);
            reset = seq inside {180, 700, 1260};
            link_up = !(seq inside {310, 311, 1110});
            config_valid = seq % 89 > 2;
            tx_ready = seq % 11 < 5;
            stimulus_epoch = 32'(seq) * 32'h125df;
            requester_id = 16'h1200 ^ 16'(seq << 3);
            offer(seq);
        end
        @(negedge clk);
        rx_valid = 0;
        tx_ready = 1;
        config_valid = 1;
        repeat (6) @(negedge clk);
        if (accepted < 450 || replaced < 250 || rejected < 200 || stalled < 350 || retired < 450 ||
            posted < 100 || consecutive_writes < 35 || malformed < 150 || interrupted_pending < 2 ||
            read_after_write < 20 || local_reads < 100 || pio_reads < 100 || h2c_reads < 100 || c2h_reads < 100 ||
            accepted != retired + interrupted_pending)
            $fatal(1, "insufficient split coverage: accepted=%0d replaced=%0d rejected=%0d stalled=%0d retired=%0d posted=%0d consecutive=%0d read_after_write=%0d local=%0d pio=%0d h2c=%0d c2h=%0d malformed=%0d interrupted=%0d",
                   accepted, replaced, rejected, stalled, retired, posted, consecutive_writes, read_after_write,
                   local_reads, pio_reads, h2c_reads, c2h_reads, malformed, interrupted_pending);
        $display("P4_SPLIT_COMPLETION_PASS cycles=%0d accepted=%0d replaced=%0d rejected=%0d stalled=%0d retired=%0d posted=%0d consecutive_writes=%0d read_after_write=%0d local_reads=%0d pio_reads=%0d h2c_reads=%0d c2h_reads=%0d malformed=%0d interrupted_pending=%0d",
                 cycles, accepted, replaced, rejected, stalled, retired, posted, consecutive_writes, read_after_write,
                 local_reads, pio_reads, h2c_reads, c2h_reads, malformed, interrupted_pending);
        $finish;
    end
endmodule
