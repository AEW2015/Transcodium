    void pace(const std::vector<Picture>& frames, uint64_t period, std::ostream& capture) {
        constexpr unsigned repeats = 2;
        constexpr uint64_t read_guard = 4096;
        constexpr uint64_t stride = 65536;
        const unsigned count = frames.size() * repeats;
        const uint64_t first = codec_cycles;
        const uint64_t hold = period * 16 / 312;
        std::vector<uint64_t> admissions(count), raw_ready(count), enc_start(count), last_pixel(count), fences(count);
        std::array<uint64_t, 2> release_at{};
        std::array<unsigned, 2> owner{};
        std::array<bool, 2> used{};
        unsigned submitted = 0, completed = 0, decoded = 0, encoded = 0, overlapping = 0;
        dut.use_wrong_address = dut.force_keyframe = 0;
        while (completed < count || used[0] || used[1]) {
            check(codec_cycles - first < count * period * 3, "paced geometry had no forward progress");

            dut.command_valid = 0;
            dut.release_valid = 0;
            for (unsigned slot = 0; slot < release_at.size(); ++slot) {
                if (!used[slot] || !release_at[slot]) continue;
                // Fail to release the current result with a wrong sequence
                // at the first cycle, then send its exact tag at expiry.
                if (codec_cycles == release_at[slot] - hold + 1) {
                    dut.release_valid = 1;
                    dut.release_sequence = (owner[slot] + 2) ^ 2u;
                    break;
                }
                if (codec_cycles >= release_at[slot]) {
                    dut.release_valid = 1;
                    dut.release_sequence = owner[slot] + 2;
                    release_at[slot] = 0;
                    used[slot] = false;
                    break;
                }
            }

            if (submitted < count && codec_cycles >= first + period * submitted) {
                const unsigned slot = submitted & 1;
                const auto& frame = frames[submitted % frames.size()];
                dut.sequence_id = submitted + 2;
                dut.input_length = frame.compressed.size();
                dut.eval();
                if (used[slot]) {
                    check(!dut.command_ready || dut.release_valid, "leased descriptor was prematurely available");
                } else if (dut.command_ready && !dut.release_valid) {
                    std::copy(frame.compressed.begin(), frame.compressed.end(), ddr.begin() + stride * slot);
                    std::fill_n(ddr.begin() + OutputOffset + stride * slot, stride, Guard);
                    owner[slot] = submitted;
                    used[slot] = true;
                    dut.command_valid = 1;
                    admissions[submitted++] = codec_cycles;
                    dut.eval();
                }
            }

            if (dut.decoded_done) {
                check(decoded < submitted && !dut.decoded_status, "unexpected overlapped decoder result");
                const auto& frame = frames[decoded % frames.size()];
                const unsigned repeat_bank_rotation = (decoded / frames.size()) * (frames.size() & 1);
                check(dut.decoded_bank == (frame.committed_slot ^ (repeat_bank_rotation & 1)), "decoded bank order changed");
                const uint64_t surface = ReferenceBase * (dut.decoded_bank + 1) + read_guard;
                check(crc32(ddr.data() + surface, ReferenceSize) == frame.decoded_crc &&
                      guarded(surface + ReferenceSize, 64), "overlapped decoded reference differs or overran the slot");
                raw_ready[decoded++] = codec_cycles;
            }
            if (dut.decoded_start && completed < submitted && enc_start[completed] && !fences[completed])
                ++overlapping;
            if (dut.encoder_start) {
                check(encoded < decoded && raw_ready[encoded], "encoder started before the reference fence");
                enc_start[encoded++] = codec_cycles;
            }
            if (dut.geometry_input_complete) {
                check(encoded != 0 && !last_pixel[encoded - 1], "unexpected last source pixel");
                last_pixel[encoded - 1] = codec_cycles;
            }
            if (dut.result_valid) {
                check(completed < submitted, "unsolicited result");
                const auto& frame = frames[completed % frames.size()];
                const unsigned slot = completed & 1;
                const uint64_t base = OutputOffset + stride * slot;
                check(dut.result_sequence == completed + 2 && !dut.status && dut.keyframe == (completed % 3 == 0) &&
                      dut.output_length == frame.expected.size(), "overlapped publication was missing or out of order");
                check(std::equal(frame.expected.begin(), frame.expected.end(), ddr.begin() + base) &&
                      guarded(base + dut.output_length, 64), "overlapped OBU differs or overran the slot");
                check(std::none_of(replies.begin(), replies.end(), [](const Reply& b) { return b.id == 3; }) &&
                      (!aw || aw->id != 3), "result preceded its AV1 write fence");
                capture.write(reinterpret_cast<char*>(ddr.data() + base), dut.output_length);
                check(capture.good(), "could not save paced capture");
                fences[completed] = codec_cycles;
                release_at[slot] = codec_cycles + hold;
                ++completed;
            }
            check(!dut.recovery_required, "healthy overlapped replay requested a reset");
            step();
        }
        wait_for([this] { return dut.quiesced; }, "drain after paced geometry");
        check(reads.empty() && replies.empty() && !aw && !w, "paced geometry failed to drain all DDR transactions");
        check(overlapping != 0 && submitted == completed && submitted == decoded && submitted == encoded,
              "the paced geometry run did not exercise overlap");
        for (unsigned frame = 0; frame < count; ++frame)
            std::cout << "picture=" << frame << " arrival=" << first + frame * period
                      << " admission=" << admissions[frame] << " raw_ready=" << raw_ready[frame]
                      << " encoder_start=" << enc_start[frame] << " last_pixel=" << last_pixel[frame]
                      << " fence=" << fences[frame] << '\n';
        std::cout << "GEOMETRY_OVERLAP_PASS frames=" << count << " overlapping_decoder_starts=" << overlapping << '\n';
    }

    void fail_overlapping_output(const Picture& first, const Picture& second) {
        constexpr uint64_t stride = 65536;
        const auto begin = codec_cycles;
        std::copy(first.compressed.begin(), first.compressed.end(), ddr.begin());
        std::copy(second.compressed.begin(), second.compressed.end(), ddr.begin() + stride);
        fail_next_output_write = true;
        dut.sequence_id = 2;
        dut.eval();
        submit(first, 2, false, false);
        dut.sequence_id = 3;
        dut.eval();
        submit(second, 3, false, false);
        bool second_running = false;
        while (!dut.result_valid) {
            if (dut.decoded_start && dut.decoded_bank == first.committed_slot)
                second_running = true;
            check(codec_cycles - begin < 40'000'000, "overlapped output error failed to retire");
            step();
        }
        check(second_running && !fail_next_output_write && dut.result_sequence == 2 && dut.status == 0xa2 &&
              !dut.output_length && !dut.keyframe && dut.recovery_required,
              "AV1 B failure did not roll back its lease with a successor already running");
        step();
        dut.sequence_id = 4;
        dut.eval();
        check(!dut.command_ready, "B failure let another command enter the pipeline");
        wait_for([this] { return dut.result_valid; }, "dependent picture retirement");
        check(dut.result_sequence == 3 && dut.status == 0xa3 && !dut.output_length && !dut.keyframe,
              "dependent picture published after an AV1 output failure");
        check(reads.empty() && replies.empty() && !aw && !w, "overlapped failure left DDR responses outstanding");
        step();
        dut.reset = 1;
        dut.eval();
        for (unsigned tick = 0; tick < 8; ++tick) step();
        dut.reset = 0;
        dut.eval();
        wait_for([this] { return dut.quiesced; }, "reset after the joined failure");
        dut.sequence_id = 2;
        dut.eval();
        std::fill_n(ddr.begin() + OutputOffset, stride, Guard);
        submit(first, 2, false, false);
        wait_for([this] { return dut.result_valid; }, "keyframe after joined failure reset");
        check(dut.result_sequence == 2 && !dut.status && dut.keyframe && dut.output_length == first.expected.size() &&
              std::equal(first.expected.begin(), first.expected.end(), ddr.begin() + OutputOffset) &&
              guarded(OutputOffset + dut.output_length, 64), "recovery keyframe differs or overran the output");
        step();
        dut.release_sequence = 2;
        dut.release_valid = 1;
        step();
        dut.release_valid = 0;
        wait_for([this] { return dut.quiesced; }, "release of recovered output");
        std::cout << "GEOMETRY_OVERLAP_B_FAULT_PASS dependent_failed=1 retry_keyframe_exact=1\n";
    }
