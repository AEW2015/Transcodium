module av1_coeff_seed_bounds_tb;
    logic clk = 0, rst;
    logic tile_init_valid, tile_init_ready;
    logic [7:0] tile_base_qindex;
    logic tile_enable_update = 0;
    logic in_valid, in_ready, in_size32, in_chroma;
    logic [2:0] in_kind;
    logic [4:0] in_context;
    logic [3:0] in_value, in_alphabet;
    logic out_valid, out_ready = 1, tile_error;
    logic [15:0] out_icdf_before, out_icdf_after;
    logic [3:0] out_symbol, out_alphabet;

    av1_coeff_cdf dut (.*);

    localparam logic [7:0] QINDEX[8] = '{0, 20, 21, 60, 61, 120, 121, 255};

    int input_cases = 0, reads = 0, min_address = 1088, max_address = -1;
    logic [1087:0] visited = '0;

    task automatic tick;
        #1 clk = 1;
        #1 clk = 0;
    endtask

    initial begin
        rst = 1;
        tile_init_valid = 0;
        in_valid = 0;
        tick();
        rst = 0;
        for (int quant = 0; quant < 8; ++quant) begin
            tile_init_valid = 1;
            tile_base_qindex = QINDEX[quant];
            #1;
            if (!tile_init_ready) $fatal(1, "cannot initialize the CDF quantizer bucket");
            tick();
            tile_init_valid = 0;
            if (int'(dut.bucket) != quant / 2) $fatal(1, "unexpected CDF bucket");
            for (int bank = 0; bank < 4; ++bank) begin
                in_size32 = 1'(bank >> 1);
                in_chroma = 1'(bank);
                for (int kind = 0; kind < 8; ++kind) begin
                    in_kind = 3'(kind);
                    for (int ctx = 0; ctx < 32; ++ctx) begin
                        int limit, row, address;
                        logic [3:0] alphabet;
                        case (kind)
                            0: begin limit = 1; alphabet = bank >= 2 ? 11 : 9; row = bank; end
                            1: begin limit = bank >= 2 ? 9 : 7; alphabet = 2; row = bank * 60 + ctx; end
                            2: begin limit = 4; alphabet = 3; row = bank * 60 + 9 + ctx; end
                            3: begin limit = 26; alphabet = 4; row = bank * 60 + 13 + ctx; end
                            4: begin limit = 21; alphabet = 4; row = bank * 60 + 39 + ctx; end
                            5: begin limit = 3; alphabet = 2; row = ((bank & 1) != 0 ? 269 : 266) + ctx; end
                            6: begin limit = 1; alphabet = 2; row = 0; end
                            7: begin limit = 13; alphabet = 2; row = (bank >= 2 ? 253 : 240) + ctx; end
                            default: $fatal(1, "unknown coefficient kind");
                        endcase
                        in_context = 5'(ctx);
                        in_alphabet = alphabet;
                        in_value = 0;
                        in_valid = 1;
                        #1;
                        input_cases++;
                        if (!in_ready || !dut.input_fire || dut.input_good != (ctx < limit))
                            $fatal(1, "unexpected CDF input eligibility");
                        if (ctx < limit && kind != 0 && kind != 6) begin
                            address = int'(dut.bucket) * 272 + int'(dut.input_row);
                            if (int'(dut.input_row) != row || address < 0 || address >= 1088)
                                $fatal(1, "admitted ROM address outside the active table");
                            tick();
                            if (dut.small_seed !== dut.small_default(11'(address)))
                                $fatal(1, "seed differs from the original 48-bit table at address %0d", address);
                            if (!out_valid || out_symbol != 0 || out_alphabet != in_alphabet ||
                                out_icdf_before != 16'd32768 || out_icdf_after != dut.small_seed[15:0])
                                $fatal(1, "initial CDF interval differs at address %0d", address);
                            min_address = address < min_address ? address : min_address;
                            max_address = address > max_address ? address : max_address;
                            visited[address] = 1'b1;
                            reads++;
                        end
                        in_valid = 0;
                    end
                end
            end
            tick();
        end
        if (tile_error || !tile_init_ready || min_address != 0 || max_address != 1087)
            $fatal(1, "incomplete ROM address coverage");
        $display("CDF_ROM_BOUNDS cases=%0d reads=%0d unique_addresses=%0d min=%0d max=%0d", input_cases, reads,
                 $countones(visited), min_address, max_address);
        $finish;
    end
endmodule
