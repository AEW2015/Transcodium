    struct NativeWrite {
        uint64_t address, at, mask;
        std::array<uint32_t, NativeBytes / 4> words;
    };

    std::deque<NativeWrite> native_writes;

    void memory_edge() {
        if (!native_writes.empty() && native_writes.front().at <= memory_cycles) {
            const auto& write = native_writes.front();
            for (unsigned byte = 0; byte < NativeBytes; ++byte) {
                if ((write.mask >> byte) & 1)
                    ddr[write.address + byte] = write.words[byte / 4] >> (8 * (byte % 4));
            }
            native_writes.pop_front();
        }

        // The single-command port has finite queue space and periodic stalls.
        // Read data are returned in command order, without consumer backpressure.
        dut.amm_ready = native_writes.size() < 24 && reads.size() < 24 && memory_cycles % 13 != 5;
        dut.amm_readdatavalid = !reads.empty() && reads.front().at <= memory_cycles;
        if (dut.amm_readdatavalid) {
            const auto& read = reads.front();
            for (unsigned word = 0; word < NativeBytes / 4; ++word) {
                uint32_t value = 0;
                for (unsigned byte = 0; byte < 4; ++byte)
                    value |= uint32_t(ddr[read.offset + 4 * word + byte]) << (8 * byte);
                dut.amm_readdata[word] = value;
            }
            auto& returning = reads.front();
            ++read_beats;
            returning.offset += NativeBytes;
            if (--returning.beats == 0) reads.pop_front();
        }
        dut.eval();
        check(!(dut.amm_read && dut.amm_write), "native port issued two commands in one cycle");
        if ((dut.amm_read || dut.amm_write) && dut.amm_ready) {
            const unsigned beats = dut.amm_burstcount;
            check(beats > 0, "native port issued a zero-length command");
            const uint64_t address = offset(DdrBase + uint64_t(dut.amm_address) * NativeBytes,
                                            beats * (NativeBytes / 32));
            if (dut.amm_read) {
                reads.push_back({{address, 0}, beats, memory_cycles + 60});
            } else {
                check(beats == 1 && address >= HdOffset, "native write exceeded its writable range");
                NativeWrite write{address, memory_cycles + 16, dut.amm_byteenable, {}};
                for (unsigned word = 0; word < NativeBytes / 4; ++word)
                    write.words[word] = dut.amm_writedata[word];
                native_writes.push_back(write);
                ++write_beats;
            }
        }

        dut.memory_clk = 1;
        dut.eval();
        dut.memory_clk = 0;
        dut.eval();
        ++memory_cycles;
    }
