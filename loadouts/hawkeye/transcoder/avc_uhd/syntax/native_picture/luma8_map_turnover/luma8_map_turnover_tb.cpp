#include "Vavc_cabac_luma8_residual.h"

#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {
struct Bin {
    unsigned mode, context, value;
    bool replace_map, replace_level;
};

struct Block {
    uint64_t significance;
    int fault;
    std::vector<Bin> bins;
    std::array<int, 64> levels;
};

struct Counts {
    unsigned macroblocks = 0, blocks = 0, compared_bins = 0, map_turnovers = 0, map_fallbacks = 0, injected_errors = 0;
};

void check(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

void tick(Vavc_cabac_luma8_residual& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

Block read(std::istream& stream) {
    Block block{};
    unsigned count;
    stream >> std::hex >> block.significance >> std::dec >> block.fault >> count;
    block.bins.resize(count);
    for (auto& bin : block.bins) stream >> bin.mode >> bin.context >> bin.value >> bin.replace_map >> bin.replace_level;
    for (auto& level : block.levels) stream >> level;
    check(bool(stream), "invalid independent LUMA8 vector");
    return block;
}

void block_replay(Vavc_cabac_luma8_residual& dut, const Block& block, unsigned index, unsigned stalls, Counts& counts) {
    bool pending = false;
    for (unsigned i = 0; i < block.bins.size(); ++i) {
        const Bin& bin = block.bins[i];
        const unsigned gaps = stalls ? (i + index) % 4 : 0;
        if (!pending) {
            unsigned wait = 0;
            while (!dut.bin_req_valid && wait < 32) {
                check(!dut.block_valid, "block retired before all oracle bins");
                tick(dut);
                ++wait;
            }
            for (unsigned hold = 0; hold <= gaps; ++hold) {
                check(dut.bin_req_valid && dut.bin_req_mode == bin.mode && dut.bin_req_context == bin.context &&
                      !dut.bin_rsp_ready, "wrong or unstable residual bin request");
                if (hold < gaps) tick(dut);
            }
            dut.bin_req_ready = 1;
            tick(dut);
            dut.bin_req_ready = 0;
        }
        for (unsigned delay = 0; delay <= gaps; ++delay) {
            check(dut.bin_rsp_ready && !dut.bin_req_valid, "residual response would retire early");
            if (delay < gaps) tick(dut);
        }
        const bool accepted_error = int(i) == block.fault;
        const bool continuation = !accepted_error && (bin.replace_map || bin.replace_level);
        const bool admit = !stalls || (i + index) % 3 != 0;
        dut.bin_req_ready = admit;
        dut.bin_rsp_valid = 1;
        dut.bin_rsp_value = bin.value;
        dut.bin_rsp_error = accepted_error;
        dut.eval();
        check(dut.bin_rsp_ready && bool(dut.bin_req_valid) == continuation, "wrong successor acceptance or termination");
        if (continuation) {
            const Bin& next = block.bins.at(i + 1);
            check(dut.bin_req_context == next.context && dut.bin_req_mode == next.mode, "precomputed successor context differs");
            if (bin.replace_map) {
                if (admit) ++counts.map_turnovers;
                else ++counts.map_fallbacks;
            }
        }
        ++counts.compared_bins;
        tick(dut);
        dut.bin_req_ready = dut.bin_rsp_valid = 0;
        dut.eval();
        if (continuation && !admit) {
            const Bin& next = block.bins.at(i + 1);
            check(dut.bin_req_valid && dut.bin_req_mode == next.mode && dut.bin_req_context == next.context,
                  "stalled successor changed on entering the registered request state");
        }
        pending = continuation && admit;
        if (accepted_error) {
            ++counts.injected_errors;
            break;
        }
    }
    for (unsigned wait = 0; !dut.block_valid && wait < 32; ++wait) {
        check(!dut.bin_req_valid, "unexpected extra request after the oracle bins");
        tick(dut);
    }
    for (unsigned hold = 0; hold <= stalls; ++hold) {
        const bool error = block.fault >= 0;
        check(dut.block_valid && dut.block_index == index && dut.block_error == error &&
              dut.block_last == (index == 3 || error), "wrong residual block publication");
        if (!error) {
            check(dut.block_coded == bool(block.significance) && dut.block_significant == block.significance,
                  "significance result differs");
            for (unsigned j = 0; j < block.levels.size(); ++j) {
                const auto actual = int16_t(dut.block_levels[j / 2] >> (16 * (j % 2)));
                check(actual == block.levels[j], "inverse scan or coefficient changed");
            }
        }
        if (hold < stalls) tick(dut);
    }
    dut.block_ready = 1;
    tick(dut);
    dut.block_ready = 0;
    ++counts.blocks;
}
}  // namespace

int main(int argc, char** argv) try {
    check(argc == 3, "expected vectors and stall count");
    std::ifstream vectors(argv[1]);
    const unsigned stalls = std::stoul(argv[2]);
    Vavc_cabac_luma8_residual dut;
    dut.clk = 0;
    dut.rst = 1;
    dut.start_valid = dut.bin_req_ready = dut.bin_rsp_valid = dut.block_ready = 0;
    tick(dut);
    dut.rst = 0;
    dut.eval();
    Counts counts;
    unsigned pattern;
    while (vectors >> pattern) {
        std::array<Block, 4> blocks;
        for (auto& block : blocks) block = read(vectors);
        check(dut.start_ready, "previous LUMA8 block group did not retire");
        dut.coded_pattern = pattern;
        dut.start_valid = 1;
        tick(dut);
        dut.start_valid = 0;
        dut.coded_pattern = pattern ^ 15;
        dut.eval();
        for (unsigned index = 0; index < 4; ++index) {
            block_replay(dut, blocks[index], index, stalls, counts);
            if (blocks[index].fault >= 0) break;
        }
        ++counts.macroblocks;
    }
    check(vectors.eof() && dut.start_ready && !dut.bin_req_valid && !dut.block_valid, "incomplete map fixture drain");
    std::cout << "LUMA8_MAP_TURNOVER_PASS macroblocks=" << counts.macroblocks << " blocks=" << counts.blocks
              << " compared_bins=" << counts.compared_bins << " map_turnovers=" << counts.map_turnovers
              << " map_fallbacks=" << counts.map_fallbacks << " injected_errors=" << counts.injected_errors
              << " stalls=" << stalls << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
