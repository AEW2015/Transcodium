    task automatic header(input int bytes, remaining, lower_address, source_position);
        rx_valid = 1;
        rx_sop = 1;
        rx_eop = 0;
        rx_error = 0;
        rx_tlp = 0;
        rx_tlp[31:0] = 32'h4a000000 | 32'(bytes / 4);
        rx_tlp[63:32] = 32'(remaining);
        rx_tlp[95:64] = {requester_id, 8'h1e, 1'b0, 7'(lower_address)};
        for (int n = 0; n < 16; n++)
            rx_tlp[128+8*n+:8] = source_byte(source_position + n);
    endtask

    task automatic empty_rx;
        @(negedge clk);
        rx_valid = 0;
        rx_error = 0;
        rx_sop = 0;
        rx_eop = 0;
    endtask

    task automatic classification_checks;
        reset();
        pcie_delay = 0;
        submit(64'h100008000, 512, 512, 0);
        issue(64'h100008000, 256);
        for (int offset = 0; offset < 256; offset += 32)
            complete_tlp(offset, 32, 256 - offset, offset, 8'h1e, 0);
        issue(64'h100008100, 256);
        complete_tlp(256, 256, 256, 0, 8'h1e, 0);
        receive_done(0, 16, 0);
        for (int index = 0; index < 512; index++)
            if (memory_words[index / 32][8*(index % 32)+:8] != source_byte(index))
                $fatal(1, "no-gap split completion mixed data at byte %0d", index);

        // With no packet in progress an unrelated SOP must not modify the
        // H2C packet state, even if its other header bits look like a CplD.
        reset();
        submit(64'h100008000, 32, 32, 0);
        issue(64'h100008000, 32);
        header(32, 32, 0, 0);
        rx_tlp[31:24] = 8'h40;
        @(negedge clk);
        complete_tlp(0, 32, 32, 0, 8'h1e, 0);
        receive_done(0, 1, 0);
        if (memory_words[0][7:0] != source_byte(0)) $fatal(1, "unrelated SOP changed the first payload byte");

        for (int bad = 0; bad < 14; bad++) begin
            reset();
            submit(64'h100008000, 32, 32, 0);
            issue(64'h100008000, 32);
            header(32, 32, 0, 0);
            case (bad)
                0: rx_tlp[68] = 1;             // expected completion index
                1: rx_tlp[66] = 1;             // alignment within the half
                2: rx_tlp[72] = !rx_tlp[72];   // DMA tag
                3: rx_tlp[80] = !rx_tlp[80];   // requester
                4: rx_tlp[32] = 1;             // remaining byte count
                5: rx_tlp[7] = 1;              // unsupported high length bit
                6: rx_tlp[0] = 1;              // dwords not a half multiple
                7: rx_tlp[14] = 1;             // poison
                8: rx_tlp[44] = 1;             // non-success completion
                9: rx_tlp[31:24] = 8'h0a;      // completion without data
                10: rx_eop = 1;                // unexpected end on header
                11: rx_error = 1;              // interface error
                12: rx_tlp[9:0] = 10'd16;      // too many halves
                13: rx_tlp[9:0] = 0;           // empty payload
                default: $fatal(1, "unknown header fault");
            endcase
            empty_rx();
            receive_done(3, 0, 1);
        end

        for (int bad = 0; bad < 4; bad++) begin
            reset();
            submit(64'h100008000, 64, 64, 0);
            issue(64'h100008000, 64);
            header(64, 64, 0, 0);
            @(negedge clk);
            rx_sop = 0;
            rx_tlp = '1;
            case (bad)
                0: rx_eop = 1;
                1: rx_sop = 1;
                2: rx_error = 1;
                3: begin
                    // The first continuation is legal. The next must finish
                    // the remaining half, with EOP set.
                    @(negedge clk);
                    rx_tlp = '0;
                end
                default: $fatal(1, "unknown continuation fault");
            endcase
            empty_rx();
            receive_done(3, 0, 1);
        end

        // A legal-looking header at the timeout edge must never commit.
        reset();
        submit(64'h100008000, 32, 32, 0);
        issue(64'h100008000, 32);
        wait (dut.watchdog == 256);
        @(negedge clk);
        header(32, 32, 0, 0);
        empty_rx();
        receive_done(4, 0, 1);

        // A simultaneous owner revocation and otherwise legal beat never
        // advances the slot, and no later command reuses the uncertain tag.
        reset();
        submit(64'h100008000, 32, 32, 0);
        issue(64'h100008000, 32);
        header(32, 32, 0, 0);
        bus_master = 0;
        empty_rx();
        receive_done(2, 0, 1);
        bus_master = 1;

        // Reset a final half after it was sampled and before its commit edge.
        reset();
        submit(64'h100008000, 32, 32, 0);
        issue(64'h100008000, 32);
        header(32, 32, 0, 0);
        @(negedge clk);
        rx_sop = 0;
        rx_eop = 1;
        rx_tlp = '1;
        empty_rx();
        reset_n = 0;
        repeat (3) @(negedge clk);
        reset_n = 1;
        submit(64'h100008000, 32, 32, 0);
        issue(64'h100008000, 32);
        complete_tlp(32, 32, 32, 0, 8'h1e, 0);
        receive_done(0, 1, 0);
        for (int index = 0; index < 32; index++)
            if (memory_words[0][8*index+:8] != source_byte(32 + index))
                $fatal(1, "reset leaked a queued beat at byte %0d", index);

        if (adjacent_packets < 7) $fatal(1, "no-gap split completion test did not exercise adjacency");
        $display("H2C_CAPTURE_EXACT cycles=%0d adjacent_packets=%0d full_and_split_bytes=512 malformed_headers=14 malformed_bodies=4 unrelated=1 timeout_edge=1 owner_loss=1 pending_reset=1",
                 compared_cycles, adjacent_packets);
    endtask
