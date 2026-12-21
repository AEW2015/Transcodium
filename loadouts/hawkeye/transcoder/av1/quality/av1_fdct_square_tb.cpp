#include "Vav1_fdct_square.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

extern "C" {
void av1_fwd_txfm2d_16x16_c(const int16_t*, int32_t*, int, uint8_t, int);
void av1_fwd_txfm2d_32x32_c(const int16_t*, int32_t*, int, uint8_t, int);
}

static constexpr unsigned size = FDCT_SIZE;
static constexpr unsigned block_samples = size * size;
static constexpr unsigned width = 1920, height = 1080, luma_samples = width * height;
using Block = std::array<uint8_t, block_samples>;

static void require(bool condition, const char* description) {
    if (!condition) throw std::runtime_error(description);
}

static uint32_t pack(const Block& block, unsigned offset) {
    uint32_t word = 0;
    for (unsigned lane = 0; lane < 4; ++lane) word |= uint32_t(block[offset + lane]) << (8 * lane);
    return word;
}

class Bench {
public:
    Bench() {
        dut.rst = 1;
        dut.clk = 0;
        dut.eval();
        tick();
        dut.rst = 0;
    }

    void block(const Block& source, const Block& prediction, bool stalls, std::ostream* cache = nullptr) {
        std::array<int16_t, block_samples> differences;
        std::array<int32_t, block_samples> golden, captured;
        for (unsigned i = 0; i < block_samples; ++i) differences[i] = int(source[i]) - int(prediction[i]);
        if constexpr (size == 32) av1_fwd_txfm2d_32x32_c(differences.data(), golden.data(), size, 0, 8);
        else av1_fwd_txfm2d_16x16_c(differences.data(), golden.data(), size, 0, 8);

        bool input_pending = false, output_held = false;
        unsigned sent = 0, retired = 0, cycles = 0;
        while (retired < block_samples && cycles < 8192) {
            if (sent < block_samples && (!stalls || rng() % 5 != 0)) input_pending = true;
            dut.pixel_valid = input_pending;
            dut.samples = input_pending ? pack(source, sent) : 0;
            dut.predictors = input_pending ? pack(prediction, sent) : 0;
            dut.coeff_ready = !stalls || rng() % 3 != 0;
            dut.eval();

            if (dut.pixel_valid && dut.pixel_ready) {
                sent += 4;
                input_pending = false;
            } else if (dut.pixel_ready) {
                ++input_stall_cycles;
            }
            require(!output_held || dut.coeff_valid, "coefficient valid dropped under backpressure");
            if (dut.coeff_valid) {
                require(sent == block_samples, "coefficient emitted before end of input");
                const unsigned y = retired / size, x = retired % size;
                require(dut.frequency_y == y && dut.frequency_x == x, "coefficient coordinate mismatch");
                require(dut.coeff_last == (retired + 4 == block_samples), "coefficient last mismatch");
                for (unsigned lane = 0; lane < 4; ++lane) {
                    const unsigned bits = dut.coeff[lane];
                    const int actual = int(bits) - ((bits & 0x80000) ? 0x100000 : 0);
                    const unsigned index = (x + lane) * size + y;
                    const int expected = golden[index];
                    if (actual != expected) {
                        std::cerr << "block " << blocks << " x=" << x + lane << " y=" << y
                                  << " actual=" << actual << " expected=" << expected << '\n';
                        throw std::runtime_error("forward DCT coefficient differs from libaom");
                    }
                    if (cache) captured[index] = actual;
                }
                if (dut.coeff_ready) retired += 4;
                else ++output_stall_cycles;
            }
            output_held = dut.coeff_valid && !dut.coeff_ready;
            tick();
            ++cycles;
        }
        require(sent == block_samples && retired == block_samples, "forward DCT block timed out");
        if (cache) cache->write(reinterpret_cast<const char*>(captured.data()), sizeof(captured));
        if (!stalls) max_no_stall_cycles = std::max(max_no_stall_cycles, cycles);
        ++blocks;
    }

    void reset_during_input() {
        dut.pixel_valid = 1;
        dut.samples = 0xffffffff;
        dut.predictors = 0;
        for (unsigned beat = 0; beat < 7; ++beat) tick();
        dut.rst = 1;
        tick();
        require(!dut.coeff_valid, "reset leaked an incomplete block");
        dut.rst = 0;
        dut.pixel_valid = 0;
    }

    unsigned blocks = 0, max_no_stall_cycles = 0;
    uint64_t input_stall_cycles = 0, output_stall_cycles = 0;

private:
    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

    Vav1_fdct_square dut;
    std::mt19937 rng{642378};
};

static void directed(Bench& test) {
    Block source{}, prediction{};
    test.reset_during_input();
    test.block(source, prediction, false);
    source.fill(255);
    test.block(source, prediction, true);
    test.block(prediction, source, true);

    for (unsigned y = 0; y < size; ++y) {
        for (unsigned x = 0; x < size; ++x) {
            source[y * size + x] = ((x + y) & 1) ? 255 : 0;
            prediction[y * size + x] = 255 - source[y * size + x];
        }
    }
    test.block(source, prediction, true);
    std::mt19937 rng(781241);
    for (unsigned i = 0; i < 256; ++i) {
        for (unsigned j = 0; j < block_samples; ++j) {
            source[j] = uint8_t(rng());
            prediction[j] = uint8_t(rng());
        }
        test.block(source, prediction, i & 1);
    }
}

static void camera(Bench& test, const char* path, unsigned count, std::ostream* cache) {
    std::ifstream input(path, std::ios::binary);
    require(bool(input) && count > 0, "invalid camera input or frame count");
    std::vector<uint8_t> picture(luma_samples * 3 / 2);
    Block source, prediction;
    prediction.fill(128);
    const unsigned plane_width = size == 32 ? width : width / 2;
    const unsigned plane_height = size == 32 ? height : height / 2;
    const unsigned planes = size == 32 ? 1 : 2;
    const unsigned initial_blocks = test.blocks;
    for (unsigned frame = 0; frame < count; ++frame) {
        input.read(reinterpret_cast<char*>(picture.data()), picture.size());
        require(size_t(input.gcount()) == picture.size(), "camera input ended early");
        for (unsigned plane = 0; plane < planes; ++plane) {
            for (unsigned top = 0; top < plane_height; top += size) {
                for (unsigned left = 0; left < plane_width; left += size) {
                    for (unsigned y = 0; y < size; ++y) {
                        const unsigned row = std::min(top + y, plane_height - 1);
                        for (unsigned x = 0; x < size; ++x) {
                            const unsigned column = left + x;
                            const unsigned offset = size == 32 ? row * width + column :
                                                    luma_samples + row * width + 2 * column + plane;
                            source[y * size + x] = picture[offset];
                        }
                    }
                    test.block(source, prediction, true, cache);
                }
            }
        }
    }
    std::cout << "camera_frames=" << count << " camera_blocks=" << test.blocks - initial_blocks << '\n';
}

int main(int argc, char** argv) try {
    Bench test;
    directed(test);
    if (argc == 3) camera(test, argv[1], std::stoul(argv[2]), nullptr);
    else if (argc == 4) {
        std::ofstream cache(argv[3], std::ios::binary);
        require(bool(cache), "cannot open checked camera coefficient cache");
        camera(test, argv[1], std::stoul(argv[2]), &cache);
        require(bool(cache), "failed to write checked camera coefficient cache");
    } else require(argc == 1, "usage: model [camera.nv12 frames [verified-coefficients.i32]]");
    require(test.input_stall_cycles && test.output_stall_cycles, "missing stall coverage");
    std::cout << "size=" << size << " blocks=" << test.blocks << " coefficients=" << test.blocks * block_samples
              << " peak_no_stall_cycles=" << test.max_no_stall_cycles << " input_stalls=" << test.input_stall_cycles
              << " output_stalls=" << test.output_stall_cycles << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
