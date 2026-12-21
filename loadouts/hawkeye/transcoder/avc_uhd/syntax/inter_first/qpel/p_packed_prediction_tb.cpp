#include "Vavc_uhd_inter_p_packed_predict.h"
#include "p_group_fixture.hpp"

#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {
using namespace p_group_fixture;

void tick(Vavc_uhd_inter_p_packed_predict &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void reset(Vavc_uhd_inter_p_packed_predict &dut) {
    dut.reset = 1;
    dut.start_valid = dut.fetch_ready = dut.fetch_response_valid = dut.out_ready = dut.invalidate_valid = 0;
    tick(dut);
    dut.reset = 0;
}

struct Memory {
    struct Beat {
        unsigned due, offset;
    };
    const std::vector<uint8_t> &reference;
    std::array<unsigned, 3> beats{};
    std::deque<Beat> pending;
    std::array<unsigned, 4> saved_offer{};
    unsigned peak = 0;
    bool held = false, saw_error = false;

    explicit Memory(const std::vector<uint8_t> &pixels) : reference(pixels) {}

    void offer(Vavc_uhd_inter_p_packed_predict &dut, unsigned cycle, bool stalls, bool fault) {
        dut.fetch_ready = pending.size() < 8 && (!stalls || cycle % 7 >= 2);
        dut.fetch_response_valid = !pending.empty() && cycle >= pending.front().due;
        dut.fetch_response_error = fault && !saw_error;
        if (dut.fetch_response_valid) {
            const unsigned offset = pending.front().offset;
            for (unsigned word = 0; word < 8; ++word) {
                dut.fetch_response_data[word] = 0;
                for (unsigned byte = 0; byte < 4; ++byte)
                    dut.fetch_response_data[word] |= uint32_t(reference[offset + 4 * word + byte]) << (8 * byte);
            }
        }
    }

    void advance(Vavc_uhd_inter_p_packed_predict &dut, unsigned cycle, bool stalls, unsigned handle) {
        const std::array<unsigned, 4> offered{dut.fetch_handle, dut.fetch_plane, dut.fetch_x, dut.fetch_y};
        if (held && (!dut.fetch_valid || offered != saved_offer))
            throw std::runtime_error("stalled aligned offer changed before acceptance");
        if (saw_error && dut.fetch_valid && !held)
            throw std::runtime_error("reference error was followed by a new or unheld request");
        held = dut.fetch_valid && !dut.fetch_ready;
        if (held) saved_offer = offered;
        if (dut.fetch_response_valid && dut.fetch_response_ready) {
            saw_error |= dut.fetch_response_error;
            pending.pop_front();
        }
        if (!dut.fetch_valid || !dut.fetch_ready) return;
        const unsigned plane = dut.fetch_plane;
        if (plane > 2 || dut.fetch_handle != handle || dut.fetch_x % 32 != 0)
            throw std::runtime_error("invalid reference handle, plane or alignment");
        const unsigned width = plane ? picture_width / 2 : picture_width;
        const unsigned height = plane ? picture_height / 2 : picture_height;
        if (dut.fetch_x + 32 > width || dut.fetch_y >= height)
            throw std::runtime_error("clamped fetch escaped the visible plane");
        const unsigned plane_offset = plane ? luma_bytes + (plane - 1) * (luma_bytes / 4) : 0;
        const unsigned offset = plane_offset + dut.fetch_y * width + dut.fetch_x;
        const unsigned delay = dut.fetch_response_error && !saw_error ? 8 : 1 + (stalls ? cycle % 4 : 0);
        pending.push_back({cycle + delay, offset});
        if (pending.size() > peak) peak = pending.size();
        ++beats[plane];
    }
};

struct Run {
    unsigned cycles, groups, peak;
    std::array<unsigned, 3> beats;
};

Run verify(Vavc_uhd_inter_p_packed_predict &dut, const std::vector<Block> &blocks,
           const std::vector<uint8_t> &reference, bool stalls, bool fault, bool invalidate_at_end) {
    Memory memory{reference};
    unsigned cycles = 0, started = 0, produced = 0;
    const unsigned target = fault ? 1 : blocks.size() * groups_per_block;
    bool invalidating = false;
    while (produced < target) {
        dut.invalidate_valid = invalidating;
        dut.start_valid = started < blocks.size();
        if (dut.start_valid) drive_block(dut, blocks[started]);
        dut.out_ready = !stalls || cycles % 13 >= 4;
        memory.offer(dut, cycles, stalls, fault);
        dut.eval();
        if (dut.start_valid && dut.start_ready) ++started;
        if (invalidate_at_end && started == blocks.size()) invalidating = true;
        if (dut.invalidate_valid && dut.invalidate_ready)
            throw std::runtime_error("invalidation retired before the macroblock");
        if (dut.out_valid) {
            const unsigned ordinal = produced % groups_per_block;
            const auto &block = blocks.at(produced / groups_per_block);
            const auto group = expected_group(block, ordinal);
            if (fault) {
                if (!dut.out_error || !dut.out_last || dut.out_pixels != 0 || produced != 0)
                    throw std::runtime_error("reference failure did not produce one terminal error");
            } else if (dut.out_error || dut.out_last != (ordinal + 1 == groups_per_block) ||
                       dut.out_x != group.x || dut.out_y != group.y || dut.out_plane != group.plane ||
                       dut.out_pixels != pixel_word(block, ordinal)) {
                throw std::runtime_error("packed YCbCr prediction differs from stock or retired out of order");
            }
            if (dut.out_ready) ++produced;
        }
        memory.advance(dut, cycles, stalls, blocks.front().handle);
        tick(dut);
        if (++cycles > 32 * target + 32) throw std::runtime_error("joined reference replay stopped");
    }
    dut.start_valid = dut.fetch_response_valid = 0;
    dut.eval();
    if (started != blocks.size() || !memory.pending.empty() || dut.out_valid || dut.fetch_valid)
        throw std::runtime_error("a pending group or request survived the terminal output");
    if (fault && (!memory.saw_error || !memory.beats[0] || memory.beats[1] || memory.beats[2]))
        throw std::runtime_error("bounded reference fault did not retire its luma requests");
    if (invalidate_at_end) {
        if (!dut.invalidate_ready) throw std::runtime_error("drained window cache did not allow invalidation");
        tick(dut);
        dut.invalidate_valid = 0;
    }
    return {cycles, produced, memory.peak, memory.beats};
}

void print(char phase, const Run &run) {
    std::cout << phase << ' ' << run.groups << ' ' << run.cycles << ' ' << run.beats[0] << ' '
              << run.beats[1] << ' ' << run.beats[2] << ' ' << run.peak << '\n';
}
}

int main(int argc, char **argv) try {
    if (argc != 3) throw std::runtime_error("expected a UHD I420 reference and native group fixture");
    std::vector<uint8_t> reference(luma_bytes * 3 / 2);
    std::ifstream surface(argv[1], std::ios::binary);
    if (!surface.read(reinterpret_cast<char *>(reference.data()), reference.size()) ||
        surface.peek() != std::char_traits<char>::eof())
        throw std::runtime_error("expected exactly one UHD I420 reference");
    auto blocks = read_blocks(argv[2]);
    for (auto &block : blocks) block.handle = 7;
    const std::vector<Block> fractional{blocks.at(1)};
    Vavc_uhd_inter_p_packed_predict dut;
    reset(dut);
    print('A', verify(dut, blocks, reference, false, false, false));
    reset(dut);
    print('B', verify(dut, blocks, reference, true, false, false));
    reset(dut);
    print('F', verify(dut, fractional, reference, true, true, false));
    print('R', verify(dut, fractional, reference, true, false, true));
    print('I', verify(dut, fractional, reference, true, false, false));
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
