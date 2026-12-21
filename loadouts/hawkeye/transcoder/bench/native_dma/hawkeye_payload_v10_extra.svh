        // Reconstruct the 64-bit address across its DWORD boundary and
        // preserve the partial final line and adjacent DDR guard bytes.
        submit(64'h00000000_ffffffe0, 64, 33, 0);
        issue(64'h00000000_ffffffe0, 32);
        complete_tlp(0, 32, 32, 96, 8'h1e, 0);
        issue(64'h00000001_00000000, 32);
        complete_tlp(32, 32, 32, 0, 8'h1e, 0);
        receive_done(0, 2, 0);
        for (int i = 0; i < 96; i++) begin
            if (memory_words[i / 32][8*(i % 32) +: 8] != (i < 33 ? source_byte(i) : 8'ha5))
                $fatal(1, "DWORD carry payload or tail wrong at byte %0d", i);
        end
        reset();

        // Keep alignment rejection even though address state is in lines.
        submit(64'h100002001, 32, 32, 0);
        receive_done(1, 0, 0);
        submit(64'h100002010, 32, 32, 0);
        receive_done(1, 0, 0);
        if (read_valid) $fatal(1, "unaligned command launched a request");

        // A split completion must match both parts of the lower address.
        submit(64'h100002000, 128, 128, 0);
        issue(64'h100002000, 128);
        complete_tlp(0, 32, 128, 0, 8'h1e, 0);
        complete_tlp(32, 96, 96, 33, 8'h1e, 0);
        receive_done(3, 0, 1);
        reset();
        submit(64'h100002000, 128, 128, 0);
        issue(64'h100002000, 128);
        complete_tlp(0, 32, 128, 0, 8'h1e, 0);
        complete_tlp(32, 96, 96, 48, 8'h1e, 0);
        receive_done(3, 0, 1);
        reset();
        submit(64'h100002000, 128, 128, 0);
        issue(64'h100002000, 128);
        complete_tlp(0, 32, 128, 0, 8'h1e, 0);
        complete_tlp(32, 32, 96, 32, 8'h1e, 0);
        complete_tlp(64, 64, 64, 64, 8'h1e, 0);
        receive_done(0, 4, 0);
        for (int i = 0; i < 160; i++) begin
            if (memory_words[i / 32][8*(i % 32) +: 8] != (i < 128 ? source_byte(i) : 8'ha5))
                $fatal(1, "three-way completion payload or guard wrong at byte %0d", i);
        end
        $display("HAWKEYE_H2C_V10_PASS DWORD carry, alignment, split low-nibble/index rejection and exact three-way completion");
        reset();
