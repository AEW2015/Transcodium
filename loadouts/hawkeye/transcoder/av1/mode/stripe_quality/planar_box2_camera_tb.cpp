#include "Vplanar_box2_packed.h"

#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {
constexpr unsigned width = 3840;
constexpr unsigned height = 2160;
constexpr unsigned source_size = width * height * 3 / 2;
constexpr unsigned destination_size = source_size / 4;
constexpr unsigned luma_size = width * height / 4;

void tick(Vplanar_box2_packed &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

uint32_t source_word(const std::vector<uint8_t> &source, unsigned offset) {
    return uint32_t(source[offset]) | uint32_t(source[offset + 1]) << 8 |
           uint32_t(source[offset + 2]) << 16 | uint32_t(source[offset + 3]) << 24;
}

void compare(const std::vector<uint8_t> &source, const std::vector<uint8_t> &scaled) {
    const std::array<unsigned, 3> source_offsets{0, width * height, width * height * 5 / 4};
    const std::array<unsigned, 3> scaled_offsets{0, luma_size, luma_size * 5 / 4};
    for (unsigned plane = 0; plane < 3; ++plane) {
        const unsigned stride = plane ? width / 2 : width;
        const unsigned rows = plane ? height / 2 : height;
        unsigned destination = scaled_offsets[plane];
        for (unsigned row = 0; row < rows; row += 2) {
            for (unsigned col = 0; col < stride; col += 2) {
                const unsigned origin = source_offsets[plane] + row * stride + col;
                const unsigned expected = (source[origin] + source[origin + 1] +
                                           source[origin + stride] + source[origin + stride + 1] + 2) / 4;
                if (expected != scaled[destination++])
                    throw std::runtime_error("FPGA box filter differs from the independent rounding reference");
            }
        }
    }
}

void write_nv12(const std::vector<uint8_t> &scaled, std::vector<uint8_t> &uv, std::ofstream &output) {
    output.write(reinterpret_cast<const char *>(scaled.data()), luma_size);
    for (unsigned i = 0; i < luma_size / 4; ++i) {
        uv[2 * i] = scaled[luma_size + i];
        uv[2 * i + 1] = scaled[luma_size * 5 / 4 + i];
    }
    output.write(reinterpret_cast<const char *>(uv.data()), uv.size());
    if (!output) throw std::runtime_error("cannot write scaled NV12 samples");
}
}

int main(int argc, char **argv) try {
    if (argc != 3) return 2;
    std::ofstream output(argv[1], std::ios::binary);
    if (!output) return 2;
    const unsigned count = std::stoul(argv[2]);
    std::vector<uint8_t> source(source_size), scaled(destination_size), uv(luma_size / 2);
    Vplanar_box2_packed dut;
    dut.rst = 1;
    dut.eval();
    tick(dut);
    dut.rst = 0;
    for (unsigned frame = 0; frame < count; ++frame) {
        if (!std::cin.read(reinterpret_cast<char *>(source.data()), source.size()))
            throw std::runtime_error("incomplete UHD source frame");
        unsigned sent = 0, received = 0, cycle = 0;
        while (received < destination_size) {
            dut.in_valid = sent < source_size;
            if (dut.in_valid)
                for (unsigned word = 0; word < 4; ++word) dut.in_pixel[word] = source_word(source, sent + word * 4);
            dut.out_ready = cycle % 11 != 1;
            dut.eval();
            if (dut.in_valid && dut.in_ready) sent += 16;
            if (dut.out_valid && dut.out_ready) {
                for (unsigned byte = 0; byte < 4; ++byte) scaled[received++] = dut.out_pixel >> (byte * 8);
                if (bool(dut.out_last) != (received == destination_size))
                    throw std::runtime_error("FPGA scaler lost a planar frame boundary");
            }
            tick(dut);
            if (++cycle > source_size / 8) throw std::runtime_error("FPGA scaler stalled");
        }
        if (sent != source_size) throw std::runtime_error("FPGA scaler retired a partial source frame");
        compare(source, scaled);
        write_nv12(scaled, uv, output);
        if ((frame + 1) % 30 == 0 || frame + 1 == count)
            std::cout << "FPGA_BOX2_EXACT frames=" << frame + 1 << std::endl;
    }
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
