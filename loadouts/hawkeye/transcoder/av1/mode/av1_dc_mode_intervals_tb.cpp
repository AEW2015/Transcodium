#include "Vav1_dc_mode_intervals.h"

#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

struct Block {
    unsigned y, x;
    std::vector<std::array<unsigned, 6>> intervals;
};

static std::vector<Block> read_oracle(const char *path) {
    std::ifstream input(path);
    std::vector<Block> blocks;
    char marker;
    while (input >> marker) {
        if (marker == 'B') {
            Block block;
            if (!(input >> block.y >> block.x)) throw std::runtime_error("bad block position");
            blocks.push_back(block);
        } else if (marker == 'S' && !blocks.empty()) {
            std::array<unsigned, 6> interval;
            for (auto &value : interval)
                if (!(input >> value)) throw std::runtime_error("bad interval");
            blocks.back().intervals.push_back(interval);
        } else {
            throw std::runtime_error("unexpected oracle line");
        }
    }
    if (blocks.size() != 1020) throw std::runtime_error("bad oracle block count");
    return blocks;
}

int main(int argc, char **argv) {
    if (argc != 3) return 2;
    Vav1_dc_mode_intervals dut;
    const auto adaptive = read_oracle(argv[1]);
    const auto frozen = read_oracle(argv[2]);
    uint64_t ticks = 0;
    const auto cycle = [&]() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++ticks;
    };
    dut.clk = 0;
    dut.rst = 1;
    dut.tile_init_valid = 0;
    dut.block_start_valid = 0;
    dut.block_done_ready = 0;
    dut.out_ready = 0;
    dut.eval();
    cycle();
    dut.rst = 0;
    unsigned events = 0, stalled_events = 0;
    for (const bool update : {true, false, true}) {
        const auto &blocks = update ? adaptive : frozen;
        dut.tile_enable_update = update;
        dut.tile_init_valid = 1;
        dut.eval();
        if (!dut.tile_init_ready) throw std::runtime_error("tile not ready to start");
        cycle();
        dut.tile_init_valid = 0;
        for (unsigned index = 0; index < blocks.size(); ++index) {
            const auto &block = blocks[index];
            if (dut.tile_init_ready || !dut.block_start_ready || dut.block_done_valid ||
                dut.block_x != block.x || dut.block_y != block.y ||
                dut.block_last != (index + 1 == blocks.size()))
                throw std::runtime_error("leaf sequence differs from libaom");
            dut.block_start_valid = 1;
            cycle();
            dut.block_start_valid = 0;
            for (const auto &expected : block.intervals) {
                const unsigned stalls = (events * 13 + index * 7) % 4;
                for (unsigned delay = 0; delay <= stalls; ++delay) {
                    dut.out_ready = delay == stalls;
                    dut.eval();
                    const std::array<unsigned, 6> observed = {
                        dut.out_kind, dut.out_context, dut.out_symbol, dut.out_alphabet,
                        dut.out_icdf_before, dut.out_icdf_after,
                    };
                    if (!dut.out_valid || dut.block_start_ready || observed != expected) {
                        std::cerr << "leaf x=" << block.x << " y=" << block.y
                                  << " event=" << events << " cycle=" << ticks << '\n';
                        for (unsigned field = 0; field < expected.size(); ++field)
                            std::cerr << observed[field] << " / " << expected[field] << '\n';
                        throw std::runtime_error("interval differs from libaom");
                    }
                    stalled_events += !dut.out_ready;
                    cycle();
                }
                ++events;
            }
            dut.out_ready = 0;
            cycle();
            if (!dut.block_done_valid || dut.out_valid || dut.block_start_ready ||
                dut.block_x != block.x || dut.block_y != block.y)
                throw std::runtime_error("leaf fence changed under stall");
            dut.block_done_ready = 1;
            cycle();
            dut.block_done_ready = 0;
        }
        dut.eval();
        if (!dut.tile_init_ready) throw std::runtime_error("last block did not retire");
    }
    dut.final();
    std::cout << events << ' ' << stalled_events << ' ' << ticks << '\n';
}
