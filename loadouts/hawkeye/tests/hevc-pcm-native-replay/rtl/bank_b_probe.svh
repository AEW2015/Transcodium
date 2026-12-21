        begin : inactive_bank_probe
            logic [31:0] inactive_status;
            int initial_reads, initial_posts;
            initial_reads = read_requests;
            initial_posts = payload_posts;

            // Both control transports share this logical memory aperture and
            // ACTIVE_STREAMS guard. Drive the BAR0 entry point in this model.
            set_address(64'h40000000);
            transact(1, 8'h72, 32'hbadbcafe, 1, inactive_status);
            transact(0, 8'h72, 0, 1, inactive_status);
            transact(0, 8'h70, 0, 0, inactive_status);
            if (inactive_status != 32'h40000000)
                $fatal(1, "rejected Bank B PIO advanced the cursor");
            set_address(0);

            // Use valid host lengths and a Bank B destination. Neither native
            // ABI may acquire a slot, emit a TLP, or touch any memory.
            bar_write(32'h410, HOST_INPUT[31:0]);
            bar_write(32'h418, HOST_INPUT[63:32]);
            bar_write(32'h420, 32'(input_padded(0)));
            bar_write(32'h428, 32'(input_bytes[0]));
            bar_write(32'h430, 1);
            bar_write(32'h438, 1);
            inactive_status = 0;
            for (int poll = 0; poll < 200 && !inactive_status[1]; ++poll) begin
                #10000;
                bar_read(32'h440, inactive_status);
            end
            if (inactive_status != 32'h706)
                $fatal(1, "Bank B H2C was not refused as NO_SLOT, status=%h", inactive_status);
            bar_write(32'h450, 1);
            bar_read(32'h440, inactive_status);
            if (inactive_status != 0) $fatal(1, "Bank B H2C refusal did not retire");

            bar_write(32'h490, HOST_OUTPUT[31:0]);
            bar_write(32'h498, HOST_OUTPUT[63:32]);
            bar_write(32'h4a0, 32'(output_padded(0) + 32));
            bar_write(32'h4a8, mark(0));
            bar_write(32'h4b0, 1);
            bar_write(32'h4b8, 1);
            bar_write(32'h4c0, 0);
            bar_write(32'h4c8, 0);
            bar_write(32'h4d0, 1);
            inactive_status = 0;
            for (int poll = 0; poll < 200 && !inactive_status[1]; ++poll) begin
                #10000;
                bar_read(32'h4d8, inactive_status);
            end
            if (inactive_status != 32'h706)
                $fatal(1, "Bank B C2H was not refused as NO_SLOT, status=%h", inactive_status);
            bar_write(32'h4e8, 1);
            bar_read(32'h4d8, inactive_status);
            if (inactive_status != 0 || read_requests != initial_reads || payload_posts != initial_posts ||
                dut.slot_a_free != 2'b11 || dut.dma_slot_block != 0)
                $fatal(1, "rejected Bank B operations changed the native traffic or Bank A ownership");
            $display("NATIVE_P8_INACTIVE_BANK_PASS pio_read=1 pio_write=1 h2c=7 c2h=7");
        end
