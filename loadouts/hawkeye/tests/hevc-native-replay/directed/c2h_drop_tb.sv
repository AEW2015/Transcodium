`timescale 1ns/1ps
module hawkeye_dma_c2h_top_tb;
    import hawkeye_mem_pkg::*;
    import hawkeye_frame_pkg::*;
    logic core_clk = 0, bank_a_clk = 0, bank_b_clk = 0;
    wire [1:0] memory_clk = {bank_b_clk, bank_a_clk};
    always #2 core_clk = !core_clk;
    always #2.5 bank_a_clk = !bank_a_clk;
    always #2.75 bank_b_clk = !bank_b_clk;
    logic reset_n = 0, link_up = 1, bus_master = 1, config_valid = 1;
    logic [15:0] requester_id = 16'h0200;
    logic [11:0] bar_address = 0;
    logic bar_write = 0, bar_selected, dma_busy;
    logic [31:0] bar_writedata = 0, bar_readdata;
    logic reserve_valid, reserve_bank, reserve_ready = 0, reserve_slot = 1;
    logic [31:0] reserve_length = 9;
    frame_tag_t reserve_tag;
    logic release_valid, release_ready = 0;
    logic tx_valid, tx_sop, tx_eop, tx_issue, tx_data_offer, hold_tx = 0;
    logic [1:0] tx_empty;
    logic [255:0] tx_tlp;
    wire mem_request_t bank_request [2];
    wire mem_response_t bank_response [2];
    wire mem_request_t bank_a = bank_request[0];
    wire mem_request_t bank_b = bank_request[1];
    mem_response_t b_reply;
    int reads = 0, posts = 0;

    wire release_ok;
    hawkeye_dma_c2h_top #(.DUAL_SLOT(1'b1), .RESERVE_TIMEOUT(32)) dut (.*);
    assign bank_response[0] = '0;
    assign bank_response[1] = b_reply;
    assign tx_issue = tx_valid && !hold_tx;

    always @(posedge bank_b_clk) begin
        if (!reset_n) b_reply <= '0;
        else begin
            b_reply.arready <= 1;
            if (bank_b.arvalid && b_reply.arready) begin
                if (bank_b.araddr != 64'h40f40000 || bank_b.arlen != 0 || bank_b.arid != 7'h7d)
                    $fatal(1, "C2H read did not follow the held lease");
                b_reply.rdata <= 256'hff091827364554637281;
                b_reply.rid <= bank_b.arid;
                b_reply.rresp <= 0;
                b_reply.rlast <= 1;
                b_reply.rvalid <= 1;
                reads <= reads + 1;
            end else if (bank_b.rready) b_reply.rvalid <= 0;
        end
    end

    always @(posedge core_clk) begin
        if (reset_n && tx_issue) begin
            if (!tx_sop || !tx_eop || tx_tlp[63:48] != requester_id)
                $fatal(1, "C2H BAR emitted malformed packet");
            case (posts)
                0: if (tx_tlp[31:0] != 32'h60000003 || tx_tlp[39:32] != 8'h1f ||
                       tx_empty != 0 || {tx_tlp[95:64], tx_tlp[127:96]} != 64'h10000f000 ||
                       tx_tlp[255:128] != 128'h091827364554637281)
                    $fatal(1, "C2H BAR produced unexpected result payload");
                1: if (tx_tlp[31:0] != 32'h60000001 || tx_empty != 1 ||
                       {tx_tlp[95:64], tx_tlp[127:96]} != 64'h10000f020 ||
                       tx_tlp[159:128] != 32'hffff0aca)
                    $fatal(1, "C2H BAR marker mismatch");
                default: $fatal(1, "extra posted C2H packet");
            endcase
            posts <= posts + 1;
        end
        if (reset_n && bank_a.arvalid)
            $fatal(1, "C2H touched the other bank");
    end

    task automatic write_word(input logic [11:0] address, input logic [31:0] value);
        @(negedge core_clk);
        bar_address = address;
        bar_write = 1;
        bar_writedata = value;
        @(negedge core_clk);
        bar_write = 0;
    endtask

    task automatic expect_word(input logic [11:0] address, input bit selected, input logic [31:0] value);
        bar_address = address;
        #1;
        if (bar_selected != selected || bar_readdata != value)
            $fatal(1, "C2H BAR %03x expected %08x saw %08x", address, value, bar_readdata);
    endtask

    task automatic configure(input logic [31:0] epoch);
        write_word(12'h490, 32'hf000);
        write_word(12'h498, 1);
        write_word(12'h4a0, 36);
        write_word(12'h4a8, 32'hffff0aca);
        write_word(12'h4b0, 1);
        write_word(12'h4b8, 7);
        write_word(12'h4c0, epoch);
        write_word(12'h4c8, 45);
        write_word(12'h4d0, 1);
    endtask

    initial begin
        repeat (6) @(negedge core_clk);
        reset_n = 1;
        expect_word(12'h400, 0, 0);
        expect_word(12'h480, 1, 32'h48444332);
        configure(8);
        if (!reserve_valid || !reserve_bank || reserve_tag != {32'd7, 32'd8, 32'd45})
            $fatal(1, "C2H did not forward stale tag intact");
        repeat (36) @(negedge core_clk);
        expect_word(12'h4d8, 1, 32'h706);
        if (reads != 0 || posts != 0 || release_valid) $fatal(1, "C2H started without the exact lease");
        write_word(12'h4e8, 1);

        configure(9);
        if (!reserve_valid || reserve_tag != {32'd7, 32'd9, 32'd45})
            $fatal(1, "C2H did not forward active tag intact");
        reserve_ready = 1;
        @(negedge core_clk);
        reserve_ready = 0;
        wait (posts == 2);
        repeat (4) @(negedge core_clk);
        expect_word(12'h4d8, 1, 3);
        expect_word(12'h4e0, 1, 9);
        if (release_valid || !dma_busy || reads != 1)
            $fatal(1, "C2H released the lease before host marker acknowledgement");
        write_word(12'h4e8, 1);
        if (!release_valid) $fatal(1, "C2H host ACK did not return the lease");
        repeat (3) @(negedge core_clk);
        if (!release_valid) $fatal(1, "C2H lease return lost under backpressure");
        release_ready = 1;
        @(negedge core_clk);
        expect_word(12'h4d8, 1, 0);
        // A new descriptor can begin on the first idle cycle after release.
        // The new low word wins and the previously retired span/high word clear.
        bar_address = 12'h490;
        bar_writedata = 32'h89ab_cdef;
        bar_write = 1;
        @(negedge core_clk);
        bar_write = 0;
        if (dut.cmd_host_base != 64'h0000_0000_89ab_cdef || dut.cmd_host_span != 0)
            $fatal(1, "stale lease descriptor leaked or the first new write was lost");
        hold_tx = 1;
        release_ready = 0;
        configure(9);
        reserve_ready = 1;
        @(negedge core_clk);
        reserve_ready = 0;
        wait (tx_valid);
        @(negedge core_clk);
        link_up = 0;
        #1;
        if (tx_valid || !tx_data_offer) $fatal(1, "C2H link qualification escaped to its data offer");
        repeat (5) @(negedge core_clk);
        expect_word(12'h4d8, 1, 32'h20f);
        write_word(12'h4e8, 1);
        if (posts != 2 || release_valid) $fatal(1, "C2H drop posted bytes or released the quarantined lease");
        reset_n = 0;
        repeat (3) @(negedge core_clk);
        reset_n = 1;
        link_up = 1;
        expect_word(12'h4d8, 1, 0);
        $display("P2_C2H_DROP_PASS exact established output, stale descriptor clear, link loss under HIP backpressure");
        $display("HAWKEYE_C2H_BAR_CDC_PASS complete lease tags, guarded Bank B slot 1, exact 9 bytes and final marker, host ACK");
        $finish;
    end
    initial begin
        #10000;
        $fatal(1, "C2H BAR watchdog");
    end
endmodule
