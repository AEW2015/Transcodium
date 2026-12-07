    void memory_edge() {
        constexpr unsigned QueueLimit = 24;
        dut.amm_ready = dut.amm_readdatavalid = 0;
        for (unsigned i = 0; i < 2; ++i) {
            auto& lane = lanes[i];
            const unsigned native_bytes = i ? 64 : 32;
            if (!lane.writes.empty() && lane.writes.front().due <= memory_ticks) {
                const auto& write = lane.writes.front();
                const unsigned slot = owner_slot(write.offset);
                bool corrupt = !inject && lane.work[slot].inject_write_fault &&
                               write.offset >= OutputOffset + slot * SlotOffset;
                for (unsigned byte = 0; byte < native_bytes; ++byte) {
                    if (!((write.mask >> byte) & 1)) continue;
                    lane.ddr[write.offset + byte] = write.words[byte / 4] >> (8 * (byte % 4));
                    if (corrupt) {
                        lane.ddr[write.offset + byte] ^= 1;
                        corrupt = false;
                        inject = true;
                        std::cout << "native_write_corruption\t" << i << '\t' << lane.work[slot].sequence
                                  << '\t' << write.offset + byte << '\t' << memory_ticks << '\n';
                    }
                }
                lane.writes.pop_front();
            }
            if (lane.writes.size() < QueueLimit && lane.reads.size() < QueueLimit && memory_ticks % 13 != 5)
                dut.amm_ready |= 1u << i;
            if (lane.reads.empty() || lane.reads.front().due > memory_ticks) continue;

            auto& read = lane.reads.front();
            dut.amm_readdatavalid |= 1u << i;
            for (unsigned word = 0; word < native_bytes / 4; ++word) {
                std::uint32_t value = 0;
                for (unsigned byte = 0; byte < 4; ++byte)
                    value |= std::uint32_t(lane.ddr[read.offset + 4 * word + byte]) << (8 * byte);
                dut.amm_readdata[i][word] = value;
            }
            ++lane.read_beats;
            ++lane.work[owner_slot(read.offset)].read_beats;
            read.offset += native_bytes;
            if (--read.beats == 0) lane.reads.pop_front();
        }

        dut.eval();
        for (unsigned i = 0; i < 2; ++i) {
            observe_read_start(i);
            auto& lane = lanes[i];
            const bool read = bit(dut.amm_read, i), write = bit(dut.amm_write, i);
            const bool ready = bit(dut.amm_ready, i);
            require(!(read && write), "native bank issued two commands in one edge");
            lane.native_command_wait.observe(read || write, ready);
            if (!(read || write) || !ready) continue;
            const unsigned native_bytes = i ? 64 : 32;
            const unsigned beats = dut.amm_burstcount[i];
            const std::uint64_t address = std::uint64_t(dut.amm_address[i]) * native_bytes;
            require(beats && address + native_bytes * beats <= DdrBytes,
                    "native command left its stream's aperture or had a zero-length burst");
            if (read) {
                lane.reads.push_back({unsigned(address), beats, memory_ticks + 60});
                lane.peak_read_queue = std::max(lane.peak_read_queue, unsigned(lane.reads.size()));
            } else {
                require(beats == 1 && address >= HdOffset, "native write left its writable range");
                NativeWrite pending{unsigned(address), memory_ticks + 16, dut.amm_byteenable[i], {}};
                for (unsigned word = 0; word < native_bytes / 4; ++word)
                    pending.words[word] = dut.amm_writedata[i][word];
                lane.writes.push_back(pending);
                lane.peak_write_queue = std::max(lane.peak_write_queue, unsigned(lane.writes.size()));
                ++lane.write_beats;
                ++lane.work[owner_slot(pending.offset)].write_beats;
            }
        }
        dut.memory_clk = 1;
        dut.eval();
        dut.memory_clk = 0;
        dut.eval();
        ++memory_ticks;
    }
