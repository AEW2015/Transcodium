`timescale 1ns/1ps
module tx_link_offer_tb;
    logic clk = 0, reset = 1, link_up = 0, bus_master = 1, config_valid = 1;
    logic [15:0] requester_id = 16'h1410;
    logic rx_valid = 0;
    logic [255:0] rx_data = '0;
    logic hip_ready = 0, h2c_data_offer = 0, c2h_data_offer = 0;
    logic c2h_sop = 1, c2h_eop = 1;
    logic [1:0] c2h_empty = 0;
    logic [255:0] h2c_tlp = '0, c2h_tlp = '0;
    wire reset_n = !reset && link_up;
    wire h2c_valid = link_up && h2c_data_offer;
    wire c2h_valid = link_up && c2h_data_offer;

    wire valid, sop, eop, start_offer, reference_start_offer, issue, reference_valid, reference_sop, reference_eop, reference_issue;
    wire [1:0] empty, reference_empty;
    wire [255:0] packet, reference_packet;
    wire [11:0] bar_address, reference_bar_address;
    wire bar_write, reference_bar_write, idle, reference_idle;
    wire [31:0] bar_value, reference_bar_value;
    wire h2c_issue, c2h_issue, ref_h2c_issue, ref_c2h_issue;
    wire tx_valid, tx_sop, tx_eop, ref_tx_valid, ref_tx_sop, ref_tx_eop;
    wire [1:0] tx_empty, ref_tx_empty;
    wire [255:0] tx_tlp, ref_tx_tlp;

    integer cycles = 0, completions = 0, smoke_read = 0, smoke_write = 0, sg_body = 0;
    integer reset_cycles = 0, link_drops = 0, legacy_beats = 0, down_candidates = 0;
    integer upl = 0, dnl = 0, stalls = 0, config_holds = 0;

    always #5 clk = !clk;

    hawkeye_native_dma_mailbox candidate_mailbox (
        .clk, .reset, .link_up, .bus_master, .config_valid, .requester_id,
        .rx_valid, .rx_sop(1'b1), .rx_eop(1'b1), .rx_error(1'b0), .rx_bar(8'h01), .rx_data,
        .tx_ready(issue), .tx_valid(valid), .tx_sop(sop), .tx_eop(eop), .tx_empty(empty), .tx_data(packet),
        .tx_data_start(start_offer), .mailbox_address(bar_address), .mailbox_write(bar_write),
        .mailbox_writedata(bar_value), .mailbox_readdata(32'h5aab_c123),
        .legacy_dma_idle(idle), .block_legacy_dma(1'b0)
    );
    hawkeye_native_dma_mailbox v4_mailbox (
        .clk, .reset, .link_up, .bus_master, .config_valid, .requester_id,
        .rx_valid, .rx_sop(1'b1), .rx_eop(1'b1), .rx_error(1'b0), .rx_bar(8'h01), .rx_data,
        .tx_ready(reference_issue), .tx_valid(reference_valid), .tx_sop(reference_sop),
        .tx_eop(reference_eop), .tx_empty(reference_empty), .tx_data(reference_packet),
        .mailbox_address(reference_bar_address), .mailbox_write(reference_bar_write),
        .mailbox_writedata(reference_bar_value), .mailbox_readdata(32'h5aab_c123),
        .tx_data_start(reference_start_offer), .legacy_dma_idle(reference_idle), .block_legacy_dma(1'b0)
    );

    hawkeye_dma_native_tx #(.USE_RAW_PRIORITY(1'b1)) candidate_tx (
        .clk, .reset_n, .link_ready(link_up), .hip_tx_ready(hip_ready),
        .legacy_valid(valid), .legacy_sop(sop), .legacy_eop(eop), .legacy_empty(empty), .legacy_tlp(packet),
        .legacy_data_start(start_offer), .legacy_issue(issue),
        .h2c_valid, .h2c_data_offer, .h2c_tlp, .h2c_issue,
        .c2h_valid, .c2h_sop, .c2h_eop, .c2h_empty, .c2h_data_offer, .c2h_tlp, .c2h_issue,
        .hip_tx_valid(tx_valid), .hip_tx_sop(tx_sop), .hip_tx_eop(tx_eop),
        .hip_tx_empty(tx_empty), .hip_tx_tlp(tx_tlp)
    );
    reference_tx v4_tx (
        .clk, .reset_n, .link_ready(link_up), .hip_tx_ready(hip_ready),
        .legacy_valid(reference_valid), .legacy_sop(reference_sop), .legacy_eop(reference_eop),
        .legacy_empty(reference_empty), .legacy_tlp(reference_packet), .legacy_data_start(reference_start_offer), .legacy_issue(reference_issue),
        .h2c_valid, .h2c_data_offer, .h2c_tlp, .h2c_issue(ref_h2c_issue),
        .c2h_valid, .c2h_sop, .c2h_eop, .c2h_empty, .c2h_data_offer, .c2h_tlp, .c2h_issue(ref_c2h_issue),
        .hip_tx_valid(ref_tx_valid), .hip_tx_sop(ref_tx_sop), .hip_tx_eop(ref_tx_eop),
        .hip_tx_empty(ref_tx_empty), .hip_tx_tlp(ref_tx_tlp)
    );

    always @(posedge clk) begin
        cycles = cycles + 1;
        if (cycles > 2) begin
            if ({valid,sop,eop,empty,idle,bar_address,bar_write,bar_value,issue,h2c_issue,c2h_issue} !==
                {reference_valid,reference_sop,reference_eop,reference_empty,reference_idle,
                 reference_bar_address,reference_bar_write,reference_bar_value,reference_issue,
                 ref_h2c_issue,ref_c2h_issue})
                $fatal(1,"mailbox or retirement differs at cycle %0d",cycles);
            if ((valid && packet !== reference_packet) ||
                {tx_valid,tx_sop,tx_eop,tx_empty} !== {ref_tx_valid,ref_tx_sop,ref_tx_eop,ref_tx_empty} ||
                (tx_valid && tx_tlp !== ref_tx_tlp))
                $fatal(1,"visible packet differs at cycle %0d",cycles);
            if ((!link_up || reset) && {issue,h2c_issue,c2h_issue,tx_valid} != 0)
                $fatal(1,"retirement escaped while link/reset held at cycle %0d",cycles);
            if (!link_up && (h2c_data_offer || c2h_data_offer || start_offer)) down_candidates++;
            if (valid && !issue && link_up && !reset) stalls++;
            if (!link_up) link_drops++;
            if (reset) reset_cycles++;
            if (link_up && !config_valid) begin
                if ({issue,h2c_issue,c2h_issue} != 0)
                    $fatal(1,"retirement escaped before configuration");
                config_holds++;
            end
            if (issue) begin
                legacy_beats++;
                if (!sop) sg_body++;
                else case (packet[31:0])
                    32'h4a000001: completions++;
                    32'h20000001: smoke_read++;
                    32'h60000001: smoke_write++;
                    default: ;
                endcase
            end
            upl += h2c_issue;
            dnl += c2h_issue;
        end
    end

    task automatic beat;
        @(negedge clk);
    endtask

    task automatic bar(input bit write_op, input int address, input int value);
        rx_data = {96'd0, value, 32'd0, 32'(address), 16'h8400, 8'h45, 8'h0f,
                   write_op ? 32'h40000001 : 32'h00000001};
        rx_valid = 1;
        beat();
        rx_valid = 0;
        beat();
    endtask

    task automatic start_scatter;
        bar(1, 'h100, 'h0010_0000);
        bar(1, 'h108, 0);
        bar(1, 'h110, 'h0000_1000);
        bar(1, 'h118, 0);
        bar(1, 'h120, 'h0020_0000);
        bar(1, 'h128, 0);
        bar(1, 'h130, 'h1295_3ab4);
        bar(1, 'h138, 'h0001_0001);
    endtask

    initial begin
        repeat (4) beat();
        reset = 0;
        link_up = 1;
        // Same-cycle offer while HIP is stalled, then BAR and smoke traffic.
        bar(0, 'h000, 0);
        repeat (4) beat();
        hip_ready = 1;
        repeat (3) beat();
        bar(1, 'h010, 'h0000_4008);
        bar(1, 'h018, 0);
        bar(1, 'h020, 'h4371_9265);
        bar(1, 'h028, 1);
        repeat (6) beat();
        if (smoke_write != 1 || smoke_read != 1) $fatal(1,"smoke stimulus missed");

        // The link drop clears prior smoke state. Scatter then sends packet
        // continuations, holds one under ready stalls, and sees another drop.
        link_up = 0;
        repeat (3) beat();
        link_up = 1;
        start_scatter();
        repeat (8) beat();
        hip_ready = 0;
        bar(0, 'h140, 0);
        repeat (3) beat();
        hip_ready = 1;
        repeat (6) beat();
        link_up = 0;
        repeat (3) beat();
        link_up = 1;
        start_scatter();
        repeat (175) beat();
        bar(0, 'h140, 0);
        repeat (4) beat();

        for (integer cycle = 0; cycle < 12000; cycle++) begin
            reset = cycle % 251 == 0;
            link_up = cycle % 17 != 0 && cycle % 17 != 1;
            hip_ready = $urandom_range(0, 4) != 0;
            config_valid = cycle % 47 >= 3;
            bus_master = cycle % 59 >= 4;
            h2c_data_offer = config_valid && bus_master && 1'($urandom);
            c2h_data_offer = config_valid && bus_master && 1'($urandom);
            {c2h_sop,c2h_eop,c2h_empty} = 4'($urandom);
            h2c_tlp = {8{32'($urandom)}};
            c2h_tlp = {8{32'($urandom)}};
            if (cycle % 13 == 0) begin
                rx_data = {128'd0, 32'h0000_0140, 16'h8400, 8'h45, 8'h0f, 32'h0000_0001};
                rx_valid = 1;
            end else rx_valid = 0;
            beat();
        end
        if (completions < 100 || smoke_read < 1 || smoke_write < 1 || sg_body < 32 ||
            reset_cycles < 40 || link_drops < 1000 || down_candidates < 800 || config_holds < 500 ||
            upl < 100 || dnl < 100 || stalls < 50)
            $fatal(1,"coverage legacy=%0d cpl=%0d smoke=%0d/%0d SG=%0d reset=%0d drop=%0d raw=%0d h2c=%0d c2h=%0d stalls=%0d",
                   legacy_beats, completions, smoke_read, smoke_write, sg_body, reset_cycles, link_drops,
                   down_candidates, upl, dnl, stalls);
        $display("P2_TX_LINK_EQ cycles=%0d legacy=%0d completions=%0d smoke=%0d/%0d sg_body=%0d drops=%0d resets=%0d raw_offline=%0d h2c=%0d c2h=%0d stalls=%0d config_holds=%0d",
                 cycles, legacy_beats, completions, smoke_read, smoke_write, sg_body, link_drops,
                 reset_cycles, down_candidates, upl, dnl, stalls, config_holds);
        $finish;
    end
endmodule
