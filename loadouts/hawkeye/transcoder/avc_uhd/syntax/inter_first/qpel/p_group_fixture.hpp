#pragma once

#include <array>
#include <cstdint>
#include <fstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace p_group_fixture {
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

inline int floor_div(int value, int divisor) {
    return value / divisor - (value % divisor < 0);
}

inline Group expected_group(const Block &block, unsigned index) {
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

template <typename Model>
void drive_block(Model &dut, const Block &block) {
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

inline uint32_t pixel_word(const Block &block, unsigned group) {
    uint32_t result = 0;
    for (unsigned byte = 0; byte < 4; ++byte)
        result |= uint32_t(block.predictions[group * 4 + byte]) << (8 * byte);
    return result;
}

inline std::vector<Block> read_blocks(const char *path) {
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
