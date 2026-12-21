#include "Vhevc_pcm_encoder_pack4.h"

#include <algorithm>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {
constexpr unsigned width = 1920, height = 1080;
constexpr unsigned luma_bytes = width * height;
constexpr unsigned units_per_row = width / 16;
constexpr unsigned unit_rows = (height + 15) / 16;
constexpr unsigned words_per_unit = 384 / 4;
constexpr unsigned words = units_per_row * unit_rows * words_per_unit;

void tick(Vhevc_pcm_encoder_pack4 &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

uint8_t sample(const std::vector<uint8_t> &nv12, unsigned unit, unsigned index) {
    const unsigned unit_x = unit % units_per_row;
    const unsigned unit_y = unit / units_per_row;
    if (index < 256) {
        const unsigned y = std::min(unit_y * 16 + index / 16, height - 1);
        const unsigned x = unit_x * 16 + index % 16;
        return nv12[y * width + x];
    }
    const unsigned chroma = index - 256;
    const unsigned y = std::min(unit_y * 8 + (chroma % 64) / 8, height / 2 - 1);
    const unsigned x = unit_x * 8 + chroma % 8;
    return nv12[luma_bytes + y * width + x * 2 + chroma / 64];
}

uint32_t packed_word(const std::vector<uint8_t> &nv12, unsigned word) {
    uint32_t data = 0;
    const auto unit = word / words_per_unit;
    const auto first = word % words_per_unit * 4;
    for (unsigned lane = 0; lane < 4; ++lane)
        data |= uint32_t(sample(nv12, unit, first + lane)) << (lane * 8);
    return data;
}
}

int main(int argc, char **argv) try {
    if (argc != 3) throw std::runtime_error("expected one 1080p NV12 picture and an HEVC output path");
    std::ifstream input(argv[1], std::ios::binary);
    std::vector<uint8_t> nv12(luma_bytes * 3 / 2);
    if (!input.read(reinterpret_cast<char *>(nv12.data()), nv12.size()) || input.peek() != std::char_traits<char>::eof())
        throw std::runtime_error("expected exactly one visible NV12 picture");
    std::ofstream output(argv[2], std::ios::binary);
    if (!output) throw std::runtime_error("cannot open output");
    Vhevc_pcm_encoder_pack4 dut;
    dut.reset = 1;
    dut.byte_ready = 0;
    dut.start_valid = 0;
    dut.pixel_valid = 0;
    tick(dut);
    dut.reset = 0;
    unsigned sent = 0, bytes = 0, cycles = 0;
    bool started = false, finished = false;
    while (!finished) {
        dut.start_valid = !started;
        dut.pixel_valid = started && sent < words;
        dut.pixels = dut.pixel_valid ? packed_word(nv12, sent) : 0;
        dut.byte_ready = cycles % 17 != 3;
        dut.eval();
        if (dut.start_valid && dut.start_ready) started = true;
        if (dut.pixel_valid && dut.pixel_ready) ++sent;
        if (dut.byte_valid && dut.byte_ready) {
            if (dut.byte_count < 1 || dut.byte_count > 4) throw std::runtime_error("invalid output word extent");
            for (unsigned lane = 0; lane < dut.byte_count; ++lane)
                output.put(char(dut.byte_data >> (lane * 8)));
            bytes += dut.byte_count;
            finished = dut.byte_last;
        }
        tick(dut);
        if (++cycles > 2 * words) throw std::runtime_error("HEVC output did not retire");
    }
    if (!output || sent != words) throw std::runtime_error("HEVC output retired without the full picture");
    std::cout << "HEVC_PCM_PACK4_PASS input_words=" << sent << " output_bytes=" << bytes
              << " cycles=" << cycles << '\n';
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
