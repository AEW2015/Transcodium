#include "Vp_group_prediction_tb.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr int picture_width = 3840, picture_height = 2160;
constexpr int luma_bytes = picture_width * picture_height;
constexpr unsigned samples_per_block = 384, groups_per_block = 96;

struct Motion { int x, y; };
struct Block {
    int x, y;
    unsigned shape, handle;
    std::array<Motion, 4> motion;
    std::array<uint8_t, samples_per_block> predictions;
};

struct Group {
    unsigned plane, x, y;
    unsigned fx, fy;
    int anchor_x, anchor_y;
};

void tick(Vp_group_prediction_tb &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

int floor_div(int value, int divisor) {
    return value / divisor - (value % divisor < 0);
}

Group expected_group(const Block &block, unsigned index) {
    const unsigned plane = index < 64 ? 0 : 1 + (index - 64) / 16;
    const auto point = index < 64 ? index : (index - 64) % 16;
    const unsigned row_groups = plane ? 2 : 4;
    const auto y = point / row_groups;
    const unsigned x = 4 * (point % row_groups);
    const auto partition_size = plane ? 4 : 8;
    const auto right = x >= partition_size;
    const auto bottom = y >= partition_size;
    const auto selection = block.shape == 1 ? right : (block.shape == 2 ? bottom : (block.shape == 3 ? 2 * bottom + right : 0));
    const auto motion = block.motion[selection];
    const int denominator = plane ? 8 : 4;
    const int integer_x = floor_div(motion.x, denominator);
    const int integer_y = floor_div(motion.y, denominator);
    const int subsample = plane ? 2 : 1;
    return {plane, x, y, unsigned(motion.x - integer_x * denominator), unsigned(motion.y - integer_y * denominator),
            block.x / subsample + int(x) + integer_x, block.y / subsample + int(y) + integer_y};
}

void drive_block(Vp_group_prediction_tb &dut, const Block &block) {
    dut.origin_x = block.x;
    dut.origin_y = block.y;
    dut.partition_shape = block.shape;
    dut.reference_handle = block.handle;
    dut.motion_x_qpel = 0;
    dut.motion_y_qpel = 0;
    for (unsigned part = 0; part < block.motion.size(); ++part) {
        dut.motion_x_qpel |= uint64_t(uint16_t(block.motion[part].x)) << (part * 16);
        dut.motion_y_qpel |= uint64_t(uint16_t(block.motion[part].y)) << (part * 16);
    }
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

uint32_t pixel_word(const Block &block, unsigned group) {
    uint32_t result = 0;
    for (unsigned byte = 0; byte < 4; ++byte)
        result |= uint32_t(block.predictions[group * 4 + byte]) << (8 * byte);
    return result;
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

std::vector<Block> read_blocks(const char *path) {
    std::ifstream source(path);
    std::vector<Block> blocks;
    Block block{};
    std::string hex;
    if (!source) throw std::runtime_error("cannot open the packed prediction fixture");
    while (source >> block.x) {
        if (!(source >> block.y >> block.shape >> block.handle) || block.shape > 3 || block.handle > 65535)
            throw std::runtime_error("invalid fixture coordinates or shape");
        for (auto &part : block.motion)
            if (!(source >> part.x >> part.y)) throw std::runtime_error("missing partition motion");
        if (!(source >> hex) || hex.size() != 2 * block.predictions.size())
            throw std::runtime_error("missing stock predictor samples");
        for (unsigned i = 0; i < block.predictions.size(); ++i)
            block.predictions[i] = std::stoul(hex.substr(2 * i, 2), nullptr, 16);
        blocks.push_back(block);
    }
    if (!source.eof() || blocks.empty()) throw std::runtime_error("missing original Sony macroblocks");
    return blocks;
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
