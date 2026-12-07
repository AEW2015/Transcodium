    localparam logic [63:0] HOST_INPUT = 64'h100001000, HOST_OUTPUT = 64'h100002000;
    localparam logic [63:0] SLOT_STRIDE = 64'h400000;
    localparam logic [31:0] MARKER = 32'h89043ce0;
    logic [31:0] value;
    int reads = 0, posts = 0;
    bit duplex_seen = 0, tx_hold = 0;

    function automatic logic [103:0] output_bytes(input logic parity);
        logic [103:0] data;
        for (int i = 0; i < 13; i++) data[8*i +: 8] = (parity ? 8'h80 : 8'h00) + 8'(i);
        return data;
    endfunction

    always @(posedge clk_125m)
        if (!reset && dut.dma_slot_block == 4'b0011) duplex_seen <= 1;

    always @(posedge pcie_clk) begin
        if (!reset && tx_valid) begin
            if (!dut.pcie.tx_sop || !dut.pcie.tx_eop)
                $fatal(1, "one-beat native or BAR packet was split");
            case (tx_data[31:24])
                8'h20: begin
                    if (tx_data[9:0] != 8 || {tx_data[95:64], tx_data[127:96]} != HOST_INPUT ||
                        tx_data[63:32] != {CARD, 8'h1e, 8'hff} || tx_empty != 2)
                        $fatal(1, "H2C Memory Read differs");
                    reads <= reads + 1;
                end
                8'h60: begin
                    if (posts > 3) $fatal(1, "unexpected native posted write");
                    if (posts % 2 == 0) begin
                        if (tx_data[9:0] != 4 || tx_data[39:32] != 8'h1f ||
                            {tx_data[95:64], tx_data[127:96]} != HOST_OUTPUT ||
                            tx_data[255:128] != {24'd0, output_bytes(posts == 2)})
                            $fatal(1, "C2H payload, parity or strobes differ, packet=%h", tx_data);
                    end else begin
                        if (tx_data[9:0] != 1 || tx_data[39:32] != 8'h0f ||
                            {tx_data[95:64], tx_data[127:96]} != HOST_OUTPUT + 32 ||
                            tx_data[159:128] != (MARKER | 32'(posts == 3)))
                            $fatal(1, "C2H ordered marker differs");
                    end
                    posts <= posts + 1;
                end
                8'h4a: begin end
                default: $fatal(1, "unexpected TX packet %08x", tx_data[31:0]);
            endcase
        end
    end

    task automatic host_completion(input bit parity, input logic [7:0] tag);
        @(negedge pcie_clk);
        rx_valid = 1;
        rx_sop = 1;
        rx_eop = 0;
        rx_bar = 0;
        rx_data = {128'd0, 32'd0, CARD, tag, 8'd0, 32'h00000020, 32'h4a000008};
        for (int i = 0; i < 16; i++) rx_data[128+8*i +: 8] = (parity ? 8'h80 : 8'h00) + 8'(i);
        @(negedge pcie_clk);
        rx_sop = 0;
        rx_eop = 1;
        rx_data = 0;
        for (int i = 0; i < 16; i++) rx_data[8*i +: 8] = (parity ? 8'h80 : 8'h00) + 8'(i+16);
        @(negedge pcie_clk);
        rx_valid = 0;
        rx_eop = 0;
    endtask

    task automatic setup_upload(input bit parity);
        bar_write(32'h410, HOST_INPUT[31:0]);
        bar_write(32'h418, HOST_INPUT[63:32]);
        bar_write(32'h420, 32);
        bar_write(32'h428, 27);
        bar_write(32'h430, parity ? 32'd2 : 32'd0);
    endtask

    task automatic setup_download(input bit parity, input int span);
        bar_write(32'h490, HOST_OUTPUT[31:0]);
        bar_write(32'h498, HOST_OUTPUT[63:32]);
        bar_write(32'h4a0, span);
        bar_write(32'h4a8, MARKER | 32'(parity));
        bar_write(32'h4b0, 0);
        bar_write(32'h4b8, 1);
        bar_write(32'h4c0, 0);
        bar_write(32'h4c8, 32'(parity));
    endtask

    task automatic stage_slot(input bit parity, input logic [31:0] length);
        logic [COMMAND_WORDS*32-1:0] packed_words;
        logic [31:0] ignored;
        frame_command_t row;
        row = '0;
        row.tag.persona_epoch = 1;
        row.tag.sequence_id = 32'(parity);
        row.random_access = 1;
        row.pts = 64'(parity);
        row.dts = 64'(parity);
        row.input_length = length;
        row.input_address = parity ? SLOT_STRIDE : 64'd0;
        row.output_address = OUTPUT_OFFSET + row.input_address;
        row.output_capacity = 65536;
        row.output_buffer = 10 + 32'(parity);
        packed_words = (COMMAND_WORDS*32)'(row);
        for (int k = 0; k < COMMAND_WORDS; k++)
            transact(1, 8'h20 + 8'(k), packed_words[k*32 +: 32], 0, ignored);
    endtask

    task automatic stage_release(input bit parity);
        logic [31:0] unused_word;
        transact(1, 8'h78, 32'(parity), 0, unused_word);
        transact(1, 8'h79, 0, 0, unused_word);
        transact(1, 8'h7a, 1, 0, unused_word);
    endtask

    task automatic take_completion(input bit parity);
        logic [COMPLETION_WORDS*32-1:0] words;
        frame_completion_t completion;
        logic [31:0] csr;
        do transact(0, 8'h68, 0, 0, csr); while (!csr[4]);
        for (int w = 0; w < COMPLETION_WORDS; w++) begin
            transact(0, 8'h40 + 8'(w), 0, 0, csr);
            words[w*32 +: 32] = csr;
        end
        completion = words[$bits(frame_completion_t)-1:0];
        if (completion.tag != {32'd1, 32'd0, 32'(parity)} || completion.status || completion.output_length != 13)
            $fatal(1, "codec gate completion lost exact ownership");
        transact(1, 8'h62, 1, 0, csr);
    endtask

    task automatic accept_input_fence;
        logic [31:0] data;
        do bar_read(32'h440, data); while (!data[1]);
        if (data != 2) $fatal(1, "H2C did not retire a clean fence, saw %h", data);
        bar_read(32'h448, data);
        if (data != 27) $fatal(1, "fenced H2C length changed");
        bar_write(32'h450, 1);
    endtask

    task automatic accept_capture(input int expected_posts);
        logic [31:0] data;
        wait (posts == expected_posts);
        do bar_read(32'h4d8, data); while (!data[1]);
        if (data != 3) $fatal(1, "C2H did not wait for host byte/marker acknowledgement");
        bar_write(32'h4e8, 1);
        do bar_read(32'h4d8, data); while (data[0]);
        if (data) $fatal(1, "C2H completion sticky after exact ACK");
    endtask

    initial begin
        repeat (8) @(negedge pcie_clk);
        reset = 0;
        repeat (40) @(negedge pcie_clk);
        cfg_address = 3;
        cfg_value = 32'h0400;
        repeat (8) @(negedge pcie_clk);
        bar_read(32'h0, value);
        if (value != 32'h48454e44) $fatal(1, "legacy native signature changed");
        bar_read(32'h148, value);
        if (value != 32'h48534731) $fatal(1, "legacy scatter signature changed");
        bar_read(32'h400, value);
        if (value != 32'h48444331) $fatal(1, "H2C signature missing");
        bar_read(32'h480, value);
        if (value != 32'h48444332) $fatal(1, "C2H signature missing");
        transact(0, 8'h6b, 0, 0, value);
        if (value != 32'h48530101) $fatal(1, "two-slot PIO capability changed");

        setup_upload(0);
        bar_write(32'h438, 1);
        wait (reads == 1);
        host_completion(0, 8'h1e);
        accept_input_fence();
        stage_slot(0, 27);
        transact(1, 8'h60, 1, 0, value);
        take_completion(0);
        set_address(OUTPUT_OFFSET);
        transact(0, 8'h72, 0, 0, value);
        if (value != 32'h03020100) $fatal(1, "ordinary PIO read did not see the exact output");
        stage_release(0);

        setup_download(0, 32);
        bar_write(32'h4d0, 1);
        do bar_read(32'h4d8, value); while (!value[1]);
        if (!value[2] || value[3] || posts != 0) $fatal(1, "bad C2H span published bytes");
        bar_write(32'h4e8, 1);
        do bar_read(32'h4d8, value); while (value[0]);
        transact(1, 8'h64, 1, 1, value);

        stage_slot(1, 28);
        setup_upload(1);
        setup_download(0, 64);
        tx_hold = 1;
        repeat (4) @(negedge pcie_clk);
        bar_write(32'h4d0, 1);
        bar_write(32'h438, 1);
        wait (dut.payload_dma.read_valid && dut.payload_dma.write_valid);
        if (dut.dma_slot_block != 4'b0011 || reads != 1 || posts)
            $fatal(1, "both native producers did not preserve their requests under TX backpressure");
        @(negedge pcie_clk);
        tx_hold = 0;
        wait (reads == 2);
        wait (dut.dma_slot_block == 4'b0011);
        transact(1, 8'h60, 1, 1, value);
        transact(1, 8'h64, 1, 1, value);
        host_completion(1, 8'h1e);
        accept_input_fence();
        transact(1, 8'h60, 1, 1, value);
        stage_slot(1, 27);
        transact(1, 8'h60, 1, 0, value);
        do transact(0, 8'h68, 0, 0, value); while (!value[4]);
        transact(1, 8'h62, 1, 1, value);
        accept_capture(2);
        transact(1, 8'h64, 1, 0, value);

        take_completion(1);
        stage_release(1);
        setup_download(1, 64);
        bar_write(32'h4d0, 1);
        accept_capture(4);
        transact(1, 8'h64, 1, 0, value);
        if (!duplex_seen || a.words[0] != 256'ha5a5a5a5_a51a1918_17161514_13121110_0f0e0d0c_0b0a0908_07060504_03020100 ||
            a.words[1] != 256'ha5a5a5a5_a59a9998_97969594_93929190_8f8e8d8c_8b8a8988_87868584_83828180)
            $fatal(1, "duplex holds or fenced input guards did not match");

        setup_upload(1);
        bar_write(32'h438, 1);
        wait (reads == 3);
        host_completion(1, 8'h1f);
        do bar_read(32'h440, value); while (!value[1]);
        if (value != 32'h30f) $fatal(1, "wrong completion did not quarantine");
        bar_write(32'h450, 1);
        bar_read(32'h440, value);
        if (value != 32'h30f || dut.dma_slot_block != 4'b0010 || posts != 4)
            $fatal(1, "quarantine released or published data");
        set_address(SLOT_STRIDE);
        transact(1, 8'h72, 32'hdeadbeef, 1, value);
        transact(1, 8'h60, 1, 1, value);
        $display("HAWKEYE_TWO_SLOT_PAYLOAD_PASS both native parities exact, duplex reservation, guards, fenced/failed release, quarantine");
        $finish;
    end

    initial begin
        #300000;
        $display("watchdog reads=%0d posts=%0d blocks=%b h2c=%d c2h=%d mailbox=%d", reads, posts,
                 dut.dma_slot_block, dut.payload_dma.bulk_upload.upload_bar.state,
                 dut.payload_dma.bulk_download.state, dut.mailbox_control.state);
        $fatal(1, "two-slot board transport watchdog");
    end
endmodule
