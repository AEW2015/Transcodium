    void load_intra_weights(const IntraCase& test) {
        for (unsigned i = 0; i < test.weights.size(); ++i) {
            if (i % 4 == 0) dut.intra_weights[i/4] = 0;
            dut.intra_weights[i/4] |= uint32_t(test.weights[i]) << (8 * (i % 4));
        }
    }

    void finish_intra(const IntraCase& test, unsigned gap) {
        const auto started_at = cycles();
        const auto state = [&] { return std::array<unsigned, 3>{dut.bits_read, dut.cod_range, dut.cod_offset}; };
        check(dut.mb_ready && dut.macroblock_address == test.address && !dut.event_ready && !dut.slice_complete,
              "embedded intra must resume the same live raster slice");
        check(state() == test.previous, "entry state differs from previous MB's terminating bin");
        dut.mb_valid = 1;
        tick();
        dut.mb_valid = 0;

        bool saw_skip = false, saw_type = false, saw_transform = false, saw_modes = false, saw_header = false;
        bool saw_end = false, drained = false;
        unsigned blocks = 0, outputs = 0, backpressure = 0;
        for (unsigned cycle = 0; outputs != 6 || !drained; ++cycle) {
            check(cycle < 12000, "embedded intra timeout");
            dut.update_ready = dut.header_ready = dut.block_ready = dut.end_ready = dut.recon_ready = cycle % (gap+1) == gap;
            dut.slice_finish = saw_end && !drained;
            drive_source(cycle, gap);
            dut.eval();
            if (dut.skip_commit) {
                check(!saw_skip && std::array<unsigned, 7>{dut.bits_read, dut.cod_range, dut.cod_offset, dut.skip_bin,
                      dut.skip_update_index, dut.skip_update_state, dut.skip_update_mps} == test.skip,
                      "embedded intra skip bin or context differs");
                saw_skip = true;
            }
            if (dut.result_valid) {
                check(saw_skip && !saw_type && dut.result_intra && !dut.result_error && state() == test.type,
                      "embedded I_NxN type or arithmetic differs");
                saw_type = true;
                dut.result_ready = 1;
            }
            if (dut.intra_transform) {
                if (state() != test.transform)
                    throw std::runtime_error("embedded I_8x8 transform checkpoint differs: " +
                                             std::to_string(dut.bits_read) + " " + std::to_string(dut.cod_range) +
                                             " " + std::to_string(dut.cod_offset));
                check(saw_type && !saw_transform, "unexpected intra transform retirement");
                saw_transform = true;
            }
            if (dut.intra_modes_valid) {
                check(saw_transform && !saw_modes && state() == test.post_modes && dut.intra_modes == test.modes &&
                      dut.intra_chroma_mode == test.chroma_mode, "embedded I_8x8 luma or chroma modes differ");
                saw_modes = true;
            }
            if (dut.intra_header && dut.header_ready) {
                check(saw_modes && !saw_header && state() == test.header && dut.intra_luma_pattern == test.luma_pattern &&
                      dut.intra_chroma_pattern == test.chroma_pattern && dut.intra_qp == test.qp &&
                      (dut.intra_delta < 64 ? int(dut.intra_delta) : int(dut.intra_delta) - 128) == test.delta, "embedded I_8x8 CBP or QP differs");
                check(dut.above_available && dut.west_available && dut.above_right_available,
                      "expected three available edges in current picture");
                auto byte = [](auto word, unsigned i) { return uint8_t(word >> (8*i)); };
                unsigned expected = 0;
                for (unsigned i = 0; i < 16; ++i)
                    check(byte(dut.above_luma[i/4], i%4) == test.edges[expected++], "current-picture above luma differs");
                for (unsigned i = 0; i < 16; ++i)
                    check(byte(dut.west_luma[i/4], i%4) == test.edges[expected++], "current-picture west luma differs");
                for (auto edge : {dut.above_right_luma, dut.above_cb, dut.west_cb, dut.above_cr, dut.west_cr})
                    for (unsigned i = 0; i < 8; ++i)
                        check(byte(edge, i) == test.edges[expected++], "current-picture chroma or above-right edge differs");
                for (auto value : {dut.corner_luma, dut.corner_cb, dut.corner_cr})
                    check(value == test.edges[expected++], "current-picture corner differs");
                saw_header = true;
            }
            if (dut.intra_block && dut.block_ready) {
                check(saw_header && blocks < test.blocks.size() && dut.intra_block_index == blocks,
                      "embedded residual block order differs");
                const auto& expected = test.blocks[blocks];
                check(dut.intra_block_coded == expected.coded && dut.intra_block_significant == expected.mask,
                      "embedded residual mask differs");
                for (unsigned i = 0; i < expected.levels.size(); ++i) {
                    const auto level = static_cast<int16_t>(dut.intra_block_levels[i/2] >> (16 * (i%2)));
                    check(level == expected.levels[i], "embedded residual coefficient differs");
                }
                ++blocks;
                check(dut.intra_block_last == (blocks == test.blocks.size()), "embedded residual last marker differs");
                if (dut.intra_block_last) check(state() == test.residual, "embedded residual arithmetic differs");
            }
            if (dut.intra_end && dut.end_ready) {
                check(!dut.intra_error && !dut.intra_end_bit && !saw_end && state() == test.end,
                      "embedded intra terminate-zero checkpoint differs or worker rejected syntax");
                saw_end = true;
            }
            if (dut.intra_pixels_valid) {
                check(!dut.intra_pixels_error && saw_end && outputs < 6 && dut.intra_pixels_index == outputs,
                      "embedded I_8x8 sample order or reconstruction status differs");
                if (dut.recon_ready) {
                    for (unsigned i = 0; i < 64; ++i) {
                        const auto actual = uint8_t(dut.intra_pixels[i/4] >> (8*(i%4)));
                        if (actual != test.pixels[64*outputs+i])
                            throw std::runtime_error("embedded I_8x8 pixel differs at chunk " + std::to_string(outputs) +
                                                     " sample " + std::to_string(i) + " got " + std::to_string(actual) +
                                                     " expected " + std::to_string(test.pixels[64*outputs+i]));
                    }
                    ++outputs;
                } else ++backpressure;
            }
            check(!dut.fetch_valid, "embedded intra attempted a reference-surface fetch");
            if (dut.slice_complete) drained = true;
            tick();
            dut.result_ready = 0;
        }
        check(saw_skip && saw_type && saw_transform && saw_modes && saw_header && saw_end && blocks == 14 &&
              !dut.slice_error && bytes_accepted == source_data.size(), "embedded intra slice replay incomplete");
        check(gap == 0 || backpressure > 0, "embedded intra stall schedule did not backpressure pixels");
        std::cout << "INTRA " << test.address << ' ' << outputs * 64 << ' ' << blocks << ' '
                  << test.edges.size() << ' ' << backpressure << ' ' << cycles() - started_at << '\n';
    }
