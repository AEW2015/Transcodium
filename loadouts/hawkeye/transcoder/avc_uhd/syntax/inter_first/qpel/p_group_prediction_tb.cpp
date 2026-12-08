#include "Vp_group_prediction_tb.h"
#include "p_group_fixture.hpp"

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using namespace p_group_fixture;

void tick(Vp_group_prediction_tb &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void drive_window(Vp_group_prediction_tb &dut, const std::vector<uint8_t> &reference, const Group &group) {
    if (group.plane != dut.group_plane || group.x != dut.group_x || group.y != dut.group_y ||
        group.anchor_x != int16_t(dut.group_anchor_x) || group.anchor_y != int16_t(dut.group_anchor_y) ||
        group.fx != dut.group_fraction_x || group.fy != dut.group_fraction_y)
        throw std::runtime_error("packed request lost its motion partition, coordinate, or phase");
    const bool luma = group.plane == 0;
    const int width = luma ? picture_width : picture_width / 2;
    const int height = luma ? picture_height : picture_height / 2;
    const int offset = luma ? 0 : luma_bytes + (group.plane - 1) * (luma_bytes / 4);
    const int columns = luma ? 9 : 5;
    const int rows = luma ? 6 : 2;
    const int before = luma ? 2 : 0;

    for (unsigned word = 0; word < 14; ++word) dut.luma_window[word] = 0;
    for (unsigned word = 0; word < 3; ++word) dut.chroma_window[word] = 0;
    for (int row = 0; row < rows; ++row) {
        const int sy = std::clamp(group.anchor_y + row - before, 0, height - 1);
        for (int col = 0; col < columns; ++col) {
            const int sx = std::clamp(group.anchor_x + col - before, 0, width - 1);
            const unsigned sample = row * columns + col;
            const unsigned bits = uint32_t(reference[offset + sy * width + sx]) << (8 * (sample % 4));
            if (luma) dut.luma_window[sample / 4] |= bits;
            else dut.chroma_window[sample / 4] |= bits;
        }
    }
}

void reset(Vp_group_prediction_tb &dut) {
    dut.reset = 1;
    dut.start_valid = dut.window_valid = dut.out_ready = 0;
    tick(dut);
    dut.reset = 0;
}

unsigned run(Vp_group_prediction_tb &dut, const std::vector<Block> &blocks,
             const std::vector<uint8_t> &reference, bool stalled) {
    reset(dut);
    unsigned cycles = 0, accepted = 0, supplied = 0, received = 0;
    bool held_window = false;
    const unsigned total = blocks.size() * groups_per_block;
    while (received < total) {
        dut.start_valid = accepted < blocks.size();
        if (dut.start_valid) drive_block(dut, blocks[accepted]);
        dut.out_ready = !stalled || cycles % 13 >= 5;
        dut.window_valid = 0;
        dut.eval();
        if (dut.request_valid) {
            const auto &block = blocks.at(supplied / groups_per_block);
            if (dut.group_handle != block.handle) throw std::runtime_error("request reference handle changed");
            drive_window(dut, reference, expected_group(block, supplied % groups_per_block));
            dut.window_valid = held_window || !stalled || cycles % 17 != 3;
        }
        dut.eval();
        if (dut.start_valid && dut.start_ready) ++accepted;
        held_window = dut.window_valid && !dut.window_ready;
        if (dut.window_valid && dut.window_ready) ++supplied;
        if (dut.out_valid) {
            const auto group = received % groups_per_block;
            if (received >= supplied || dut.out_error || dut.out_last != (group + 1 == groups_per_block) ||
                dut.pixels != pixel_word(blocks.at(received / groups_per_block), group))
                throw std::runtime_error("packed prediction differs from stock pixels or macroblock boundary");
            if (dut.out_ready) ++received;
        }
        tick(dut);
        if (++cycles > 3 * total + 32) throw std::runtime_error("packed group stream stopped");
    }
    if (accepted != blocks.size() || supplied != total || dut.out_valid || dut.request_valid)
        throw std::runtime_error("packed group stream lost or duplicated a request");
    return cycles;
}

void reject_unaligned(Vp_group_prediction_tb &dut, Block block) {
    reset(dut);
    ++block.x;
    dut.start_valid = 1;
    drive_block(dut, block);
    dut.eval();
    if (!dut.start_ready) throw std::runtime_error("invalid origin was not accepted for error reporting");
    tick(dut);
    dut.start_valid = 0;
    for (unsigned delay = 0; delay < 4; ++delay) {
        dut.eval();
        if (dut.request_valid) throw std::runtime_error("invalid origin escaped as a reference read");
        tick(dut);
    }
    if (!dut.out_valid || !dut.out_error || !dut.out_last || dut.pixels != 0)
        throw std::runtime_error("invalid origin did not produce one terminal error group");
    dut.out_ready = 1;
    tick(dut);
    if (dut.out_valid) throw std::runtime_error("terminal error group was duplicated");
}


}

int main(int argc, char **argv) try {
    if (argc != 3) throw std::runtime_error("expected a UHD I420 reference and native group fixture");
    std::vector<uint8_t> reference(luma_bytes * 3 / 2);
    std::ifstream surface(argv[1], std::ios::binary);
    if (!surface.read(reinterpret_cast<char *>(reference.data()), reference.size()) ||
        surface.peek() != std::char_traits<char>::eof())
        throw std::runtime_error("expected exactly one UHD I420 reference");
    const auto blocks = read_blocks(argv[2]);
    Vp_group_prediction_tb dut;
    const auto unstalled = run(dut, blocks, reference, false);
    const auto stalled = run(dut, blocks, reference, true);
    reject_unaligned(dut, blocks.front());
    std::cout << blocks.size() << ' ' << blocks.size() * groups_per_block << ' ' << unstalled << ' ' << stalled << '\n';
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
