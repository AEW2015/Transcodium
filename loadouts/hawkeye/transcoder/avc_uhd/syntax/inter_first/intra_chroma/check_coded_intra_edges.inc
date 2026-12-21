    void check_coded_intra_edges(const IntraCase& test, unsigned gap) {
        tick();
        check(dut.edge_write_complete, "coded intra edge store did not commit the current macroblock");
        auto sample = [&](unsigned index) {
            return uint8_t(dut.committed_edges[index/4] >> (8*(index%4)));
        };
        for (unsigned i = 0; i < 16; ++i) {
            const unsigned right = 64 * (1 + 2 * (i/8)) + 8*(i%8) + 7;
            const unsigned bottom = 64 * (2 + i/8) + 56 + i%8;
            check(sample(48+i) == test.pixels[right] && sample(16+i) == test.pixels[bottom],
                  "coded intra luma edge differs after line-store commit");
        }
        for (unsigned plane = 0; plane < 2; ++plane) {
            const unsigned offset = 8 * (1 - plane);
            for (unsigned i = 0; i < 8; ++i) {
                const unsigned base = 64 * (4 + plane);
                check(sample(32+offset+i) == test.pixels[base+8*i+7] &&
                      sample(offset+i) == test.pixels[base+56+i],
                      "coded intra chroma edge differs after line-store commit");
            }
        }

        dut.slice_finish = 1;
        for (unsigned cycle = 0; !dut.slice_complete && cycle < 500; ++cycle) {
            drive_source(cycle, gap);
            tick();
        }
        check(dut.slice_complete && !dut.slice_error && bytes_accepted == source_data.size(),
              "target proof window did not drain the native CABAC bytes");
        std::cout << "INTRA_EDGES " << test.address << " 64\n";
    }
