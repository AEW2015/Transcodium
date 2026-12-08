#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

extern "C" {
void av1_inv_txfm2d_add_16x16_c(const int32_t*, uint16_t*, int, uint8_t, int);
void av1_inv_txfm2d_add_32x32_c(const int32_t*, uint16_t*, int, uint8_t, int);
int16_t av1_dc_quant_QTX(int qindex, int delta, int bit_depth);
int16_t av1_ac_quant_QTX(int qindex, int delta, int bit_depth);
}

template<unsigned size>
uint64_t reconstruct_plane(std::istream& cache, std::ostream& output, unsigned qindex, unsigned keep) {
    constexpr unsigned width = size == 32 ? 1920 : 960;
    constexpr unsigned height = size == 32 ? 1080 : 540;
    constexpr int scale = size == 32 ? 1 : 0;
    std::vector<uint8_t> picture(width * height);
    std::array<int32_t, size * size> coefficients;
    std::array<uint16_t, size * size> samples;
    const int dc = av1_dc_quant_QTX(qindex, 0, 8), ac = av1_ac_quant_QTX(qindex, 0, 8);
    uint64_t nonzero = 0;
    for (unsigned top = 0; top < height; top += size) {
        for (unsigned left = 0; left < width; left += size) {
            if (!cache.read(reinterpret_cast<char*>(coefficients.data()), sizeof(coefficients)))
                throw std::runtime_error("checked RTL coefficient cache ended early");
            for (unsigned x = 0; x < size; ++x) {
                for (unsigned y = 0; y < size; ++y) {
                    const unsigned index = x * size + y;
                    const int step = index == 0 ? dc : ac;
                    const int coefficient = x < keep && y < keep ? coefficients[index] : 0;
                    const int level = ((std::abs(coefficient) << scale) + step / 2) / step;
                    const int dequant = level * step >> scale;
                    coefficients[index] = coefficient < 0 ? -dequant : dequant;
                    nonzero += level != 0;
                }
            }
            samples.fill(128);
            if constexpr (size == 32) av1_inv_txfm2d_add_32x32_c(coefficients.data(), samples.data(), size, 0, 8);
            else av1_inv_txfm2d_add_16x16_c(coefficients.data(), samples.data(), size, 0, 8);
            for (unsigned y = 0; y < size && top + y < height; ++y)
                for (unsigned x = 0; x < size; ++x)
                    picture[(top + y) * width + left + x] = samples[y * size + x];
        }
    }
    output.write(reinterpret_cast<const char*>(picture.data()), picture.size());
    return nonzero;
}

int main(int argc, char** argv) try {
    if (argc != 7) throw std::runtime_error("usage: sweep luma.i32 chroma.i32 diagnostic.i420 frames qindex luma-keep");
    std::ifstream luma(argv[1], std::ios::binary), chroma(argv[2], std::ios::binary);
    std::ofstream output(argv[3], std::ios::binary);
    const unsigned frames = std::stoul(argv[4]), qindex = std::stoul(argv[5]), keep = std::stoul(argv[6]);
    if (!luma || !chroma || !output || !frames || !qindex || qindex > 255 || !keep || keep > 32)
        throw std::runtime_error("invalid cache sweep settings");
    uint64_t nz_luma = 0, nz_chroma = 0;
    for (unsigned frame = 0; frame < frames; ++frame) {
        nz_luma += reconstruct_plane<32>(luma, output, qindex, keep);
        nz_chroma += reconstruct_plane<16>(chroma, output, qindex, (keep + 1) / 2);
        nz_chroma += reconstruct_plane<16>(chroma, output, qindex, (keep + 1) / 2);
    }
    std::cout << nz_luma << ' ' << nz_chroma << '\n';
    return output ? 0 : 1;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
