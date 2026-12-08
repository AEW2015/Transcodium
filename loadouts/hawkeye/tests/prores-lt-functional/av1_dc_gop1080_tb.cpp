// Standalone driver for planar I420 input, low-overhead AV1, and reconstructed I420.
#include "Vav1_dc_gop1080.h"
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

int main(int argc, char **argv) try {
    const bool always_ready = argc == 5 && std::string(argv[4]) == "--no-stalls";
    if (argc != 4 && !always_ready)
        throw std::runtime_error("usage: sim raw_i420 obu reconstructed_i420 [--no-stalls]");
    std::ifstream raw(argv[1], std::ios::binary);
    std::ofstream obu(argv[2], std::ios::binary);
    std::ofstream recon(argv[3], std::ios::binary);
    if (!raw || !obu || !recon)
        throw std::runtime_error("could not open an input/output file");

    Vav1_dc_gop1080 dut;
    uint64_t cycles = 0;
    uint64_t frames = 0;
    std::mt19937 rng(60242);
    auto tick = [&]() {
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
        ++cycles;
    };
    dut.rst = 1;
    dut.pixel_valid = 0;
    dut.byte_ready = 0;
    dut.recon_sb = 0;
    tick();
    dut.rst = 0;
    tick();

    std::vector<uint8_t> pixels(1920 * 1080 * 3 / 2);
    while (raw.read(reinterpret_cast<char *>(pixels.data()), pixels.size())) {
        size_t input_index = 0;
        bool done = false;
        bool stalled = false;
        unsigned previous_byte = 0;
        bool previous_last = false;
        const uint64_t start = cycles;
        uint64_t output_start = 0;
        uint64_t frame_bytes = 0;
        while (!done) {
            dut.pixel_valid = input_index < pixels.size() && (always_ready || rng() % 8 != 0);
            dut.pixel = input_index < pixels.size() ? pixels[input_index] : 0;
            dut.byte_ready = always_ready || rng() % 5 != 0;
            dut.eval();

            if (dut.error || cycles - start > 7000000)
                throw std::runtime_error("encoder failed or timed out");
            if (stalled && (!dut.byte_valid || dut.byte_data != previous_byte ||
                            dut.byte_last != previous_last))
                throw std::runtime_error("output changed under backpressure");

            stalled = dut.byte_valid && !dut.byte_ready;
            previous_byte = dut.byte_data;
            previous_last = dut.byte_last;
            if (dut.pixel_valid && dut.pixel_ready)
                ++input_index;
            if (dut.byte_valid && dut.byte_ready) {
                if (frame_bytes == 0)
                    output_start = cycles;
                obu.put(static_cast<char>(dut.byte_data));
                ++frame_bytes;
                done = dut.byte_last;
            }
            tick();
        }
        if (input_index != pixels.size())
            throw std::runtime_error("frame ended before complete input was accepted");

        const uint64_t frame_cycles = cycles - start;
        std::array<std::array<uint8_t, 3>, 510> colors;
        for (unsigned slot = 0; slot < colors.size(); ++slot) {
            dut.recon_sb = slot;
            dut.eval();
            colors[slot] = {dut.recon_y, dut.recon_u, dut.recon_v};
        }
#ifdef AV1_BOTTOM_LUMA_AC
        std::array<uint8_t, 1920> bottom;
        dut.pixel_valid = 0;
        dut.recon_sb = 0;
        tick();
        dut.recon_sb = 510;
        for (unsigned x = 0; x < bottom.size(); ++x) {
            dut.eval();
            bottom[x] = dut.recon_y;
            tick();
        }
        dut.recon_sb = 0;
#endif
        for (unsigned plane = 0; plane < 3; ++plane) {
            const unsigned width = plane == 0 ? 1920 : 960;
            const unsigned height = plane == 0 ? 1080 : 540;
            const unsigned step = plane == 0 ? 64 : 32;
            for (unsigned y = 0; y < height; ++y) {
                for (unsigned x = 0; x < width; ++x) {
                    uint8_t value = colors[(y / step) * 30 + x / step][plane];
#ifdef AV1_BOTTOM_LUMA_AC
                    if (plane == 0 && y >= 1024)
                        value = bottom[x];
#endif
                    recon.put(static_cast<char>(value));
                }
            }
        }
        std::cout << frames << " " << frame_bytes << " " << frame_cycles
                  << " " << output_start - start << "\n";
        ++frames;
    }
    if (!frames || raw.gcount() != 0 || !raw.eof() || !obu || !recon)
        throw std::runtime_error("empty or truncated input/output");
    return 0;
} catch (const std::exception &e) {
    std::cerr << e.what() << "\n";
    return 1;
}
