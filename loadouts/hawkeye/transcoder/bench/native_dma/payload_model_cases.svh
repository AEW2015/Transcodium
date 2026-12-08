    localparam logic [63:0] HOST_INPUT = 64'h100001000, HOST_OUTPUT = 64'h100002000;
    localparam logic [103:0] EXPECTED_OUTPUT = 104'h67_08090a0b_10203040_50607080;
    localparam logic [31:0] HOST_MARKER = 32'h89043ce1;
    logic [31:0] value;
    int reads = 0, posts = 0;

    always @(posedge pcie_clk) begin
        if (!reset && tx_valid) begin
            case (tx_data[31:24])
                8'h20: begin
                    if (tx_data[9:0] != 8 || {tx_data[95:64], tx_data[127:96]} != HOST_INPUT ||
                        tx_data[63:32] != {CARD, 8'h1e, 8'hff} || tx_empty != 2)
                        $fatal(1, "integrated native H2C Memory Read differs");
                    reads <= reads + 1;
                end
                8'h60: begin
                    if (posts == 0) begin
                        if (tx_data[9:0] != 4 || tx_data[39:32] != 8'h1f ||
                            {tx_data[95:64], tx_data[127:96]} != HOST_OUTPUT ||
                            tx_data[255:128] != {24'd0, EXPECTED_OUTPUT})
                            $fatal(1, "integrated C2H payload or byte enables differ");
                    end else if (posts == 1) begin
                        if (tx_data[9:0] != 1 || tx_data[39:32] != 8'h0f ||
                            {tx_data[95:64], tx_data[127:96]} != HOST_OUTPUT + 32 ||
                            tx_data[159:128] != HOST_MARKER)
                            $fatal(1, "integrated C2H ordered marker differs");
                    end else $fatal(1, "unexpected extra posted write");
                    posts <= posts + 1;
                end
                8'h4a: begin end
                default: $fatal(1, "unexpected integrated TX packet %08x", tx_data[31:0]);
            endcase
        end
    end

    task automatic host_completion;
        @(negedge pcie_clk);
        rx_valid = 1;
        rx_sop = 1;
        rx_eop = 0;
        rx_bar = 0;
        rx_data = {128'h0f0e0d0c_0b0a0908_07060504_03020100, 32'd0, CARD, 8'h1e, 8'd0,
                   32'h00000020, 32'h4a000008};
        @(negedge pcie_clk);
        rx_sop = 0;
        rx_eop = 1;
        rx_data = {128'd0, 128'h1f1e1d1c_1b1a1918_17161514_13121110};
        @(negedge pcie_clk);
        rx_valid = 0;
        rx_eop = 0;
    endtask

    task automatic upload;
        bar_write(32'h410, HOST_INPUT[31:0]);
        bar_write(32'h418, HOST_INPUT[63:32]);
        bar_write(32'h420, 32);
        bar_write(32'h428, 27);
        bar_write(32'h430, 0);
        bar_write(32'h438, 1);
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
        transact(0, 8'h00, 0, 0, value);
        if (value != 32'h48534331) $fatal(1, "original PIO mailbox signature changed");
        set_address(64'd24);
        transact(1, 8'h72, 32'ha5a5a5a5, 0, value);
        transact(1, 8'h72, 32'ha5a5a5a5, 0, value);

        upload();
        wait (reads == 1);
        set_address(0);
        transact(1, 8'h72, 32'hffffffff, 1, value);
        transact(1, 8'h60, 1, 1, value);
        host_completion();
        do bar_read(32'h440, value); while (!value[1]);
        if (value != 2 || a_stored != 256'ha5a5a5a5_a51a1918_17161514_13121110_0f0e0d0c_0b0a0908_07060504_03020100)
            $fatal(1, "integrated H2C payload, guard or fence mismatch");
        bar_read(32'h448, value);
        if (value != 27) $fatal(1, "integrated H2C length mismatch");
        bar_write(32'h450, 1);

        submit_frame(0, 32'd1);
        do transact(0, 8'h68, 0, 0, value); while (!value[4]);
        transact(1, 8'h62, 1, 0, value);
        set_address(OUTPUT_OFFSET);
        transact(0, 8'h72, 0, 0, value);
        if (value != 32'h50607080) $fatal(1, "legacy PIO output read changed");
        bar_write(32'h490, HOST_OUTPUT[31:0]);
        bar_write(32'h498, HOST_OUTPUT[63:32]);
        bar_write(32'h4a0, 64);
        bar_write(32'h4a8, HOST_MARKER);
        bar_write(32'h4b0, 0);
        bar_write(32'h4b8, 1);
        bar_write(32'h4c0, 0);
        bar_write(32'h4c8, 1);
        bar_write(32'h4d0, 1);
        wait (posts == 2);
        do bar_read(32'h4d8, value); while (!value[1]);
        if (value != 3) $fatal(1, "C2H did not hold leased output until host ACK");
        transact(1, 8'h64, 1, 1, value);
        bar_write(32'h4e8, 1);
        do bar_read(32'h4d8, value); while (value[0]);
        transact(1, 8'h64, 1, 0, value);

        upload();
        wait (reads == 2);
        do bar_read(32'h440, value); while (!value[1]);
        if (value != 32'h40f) $fatal(1, "timed-out H2C did not quarantine");
        bar_write(32'h450, 1);
        transact(1, 8'h72, 32'hffffffff, 1, value);
        bar_read(32'h440, value);
        if (value != 32'h40f || reads != 2 || posts != 2) $fatal(1, "quarantine was reopened");
        $display("HAWKEYE_PAYLOAD_MODEL_PASS legacy BAR/PIO, guarded 27-byte H2C, exact 13-byte C2H with marker, collision rejection and timeout isolation");
        $finish;
    end

    initial begin
        #200000;
        $display("PIO state=%b a_host=%b a_bus_owner=%b a_idle=%b a_base_idle=%b banks_request=%b banks_response=%b a_req=%h a_rsp=%h",
                 dut.mailbox_control.state, dut.a_host_arbiter.state,
                 dut.payload_dma.banks[0].arbitration.owner, dut.a_idle, dut.base_bridge_idle[0],
                 dut.bank_request_valid, dut.bank_response_valid, dut.bridge_request_a, dut.bridge_response_a);
        $fatal(1, "integrated payload model timeout reads=%0d posts=%0d transactions=%0d H2C=%0d C2H=%0d owner=%0d slot=%b input=%b legacy_idle=%b",
               reads, posts, transactions, dut.payload_dma.bulk_upload.upload_bar.state,
               dut.payload_dma.bulk_download.state, dut.payload_dma.ownership.state,
               dut.bulk_block, dut.input_available, dut.pcie_legacy_dma_idle);
    end
endmodule
