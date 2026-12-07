#include "Vhuffyuv_yuv422_encoder.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

double sc_time_stamp() { return 0; }

static void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

static void tick(Vhuffyuv_yuv422_encoder& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static void append_word(std::vector<uint8_t>& bytes, uint32_t word) {
    for (unsigned position = 0; position < 32; position += 8)
        bytes.push_back(word >> position);
}

static void write(const std::string& file, const std::vector<uint8_t>& bytes) {
    std::ofstream stream(file, std::ios::binary);
    stream.write(reinterpret_cast<const char*>(bytes.data()), bytes.size());
    require(stream.good(), "could not write HuffYUV fixture");
}

static uint32_t pack(unsigned y0, unsigned cb, unsigned y1, unsigned cr) {
    return (y0 & 255) | ((cb & 255) << 8) | ((y1 & 255) << 16) | ((cr & 255) << 24);
}

enum class Pattern { Flat, Chart, Noise, AllDeltas };

static std::vector<uint32_t> pixels(unsigned width, unsigned height, Pattern pattern, unsigned seed) {
    std::mt19937 noise(seed);
    std::vector<uint32_t> raster;
    unsigned y = 7, u = 11, v = 253;
    for (unsigned row = 0; row < height; ++row) {
        for (unsigned x = 0; x < width; x += 2) {
            switch (pattern) {
            case Pattern::Flat: raster.push_back(pack(67 + seed, 106, 67 + seed, 148)); break;
            case Pattern::Chart:
                raster.push_back(pack(x + row + seed, 64 + (x / 16) + row / 4,
                                      x + row + 1 + seed, 192 - (x / 16) - row / 4));
                break;
            case Pattern::Noise: raster.push_back(noise()); break;
            case Pattern::AllDeltas: {
                const unsigned delta = raster.size() & 255;
                const unsigned first = y + delta;
                y = first + delta;
                u -= delta;
                v += delta;
                raster.push_back(pack(first, u, y, v));
                break;
            }
            }
        }
    }
    return raster;
}

static void replay(Vhuffyuv_yuv422_encoder& dut, const std::string& dir, const std::string& name,
                   unsigned width, unsigned height, Pattern pattern, unsigned phase, bool stalls) {
    const auto raster = pixels(width, height, pattern, phase);
    dut.pairs_per_frame = raster.size();
    dut.frame_valid = 1;
    dut.eval();
    require(dut.frame_ready, "HuffYUV frame slot did not retire");
    tick(dut);
    dut.frame_valid = 0;
    bool done = false, offered = false, held = false, held_last = false;
    uint32_t held_word = 0;
    size_t supplied = 0;
    uint64_t cycles = 1, first = 0, sink_wait = 0;
    std::vector<uint8_t> compressed;
    while (!done) {
        offered = supplied < raster.size() && (offered || !stalls || cycles % 17 > 2);
        dut.pair_valid = offered;
        dut.pair_yuyv = offered ? raster[supplied] : 0;
        dut.word_ready = !stalls || cycles % 11 > 2;
        dut.eval();
        if (held)
            require(dut.word_valid && dut.word_data == held_word && dut.word_last == held_last,
                    "HuffYUV output changed while stalled");
        held = dut.word_valid && !dut.word_ready;
        held_last = dut.word_last;
        held_word = dut.word_data;
        sink_wait += held;
        if (dut.pair_valid && dut.pair_ready) {
            ++supplied;
            offered = false;
        }
        if (dut.word_valid && dut.word_ready) {
            if (compressed.empty()) first = cycles;
            append_word(compressed, dut.word_data);
            done = dut.word_last;
        }
        tick(dut);
        require(++cycles < 500 + 4 * raster.size(), "HuffYUV output timed out");
    }
    require(supplied == raster.size() && dut.frame_ready, "HuffYUV frame did not consume its declared pairs");
    std::vector<uint8_t> source;
    source.reserve(raster.size() * 4);
    for (uint32_t pair : raster) append_word(source, pair);
    write(dir + "/" + name + ".yuyv", source);
    write(dir + "/" + name + ".hfy", compressed);
    std::cout << name << ',' << width << ',' << height << ',' << stalls << ',' << phase << ','
              << cycles << ',' << first << ',' << sink_wait << ',' << compressed.size() << '\n';
}

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    try {
        Vhuffyuv_yuv422_encoder dut;
        dut.rst = 1;
        tick(dut);
        dut.rst = 0;
        dut.frame_valid = 1;
        dut.pairs_per_frame = 0;
        tick(dut);
        require(!dut.frame_ready && !dut.word_valid, "zero-pair descriptor was accepted");
        dut.frame_valid = 0;
        std::cout << "fixture,width,height,stalls,phase,cycles,first_word_cycle,stalled_word_cycles,encoded_bytes\n";
        const std::string path = argv[1];
        replay(dut, path, "single_pair", 2, 1, Pattern::Flat, 0, true);
        replay(dut, path, "two_pairs", 2, 2, Pattern::Noise, 1, false);
        replay(dut, path, "deltas", 524, 3, Pattern::AllDeltas, 9, true);
        for (unsigned frame = 0; frame < 3; ++frame) {
            const std::string label = "sequence_" + std::to_string(frame);
            replay(dut, path, label, 352, 288, Pattern::Chart, 7 + frame, frame == 1);
        }
        if (std::string_view(argv[2]) == "full") {
            replay(dut, path, "hd_flat", 1920, 1080, Pattern::Flat, 2, false);
            replay(dut, path, "hd_chart", 1920, 1080, Pattern::Chart, 7, false);
            replay(dut, path, "hd_noise", 1920, 1080, Pattern::Noise, 0x672c4a, true);
        }
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
