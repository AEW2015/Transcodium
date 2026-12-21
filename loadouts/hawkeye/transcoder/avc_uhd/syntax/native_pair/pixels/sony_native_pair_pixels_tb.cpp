#include "Vsony_native_pair_pixels_tb.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
void require(bool success, const std::string& message) {
    if (!success) throw std::runtime_error(message);
}

unsigned nibble(char value) {
    if (value >= '0' && value <= '9') return value - '0';
    require(value >= 'a' && value <= 'f', "invalid vector hex");
    return value - 'a' + 10;
}

std::vector<uint8_t> bytes(const std::string& hex) {
    require(hex.size() % 2 == 0, "partial hexadecimal byte");
    std::vector<uint8_t> data;
    data.reserve(hex.size() / 2);
    for (std::size_t i = 0; i < hex.size(); i += 2)
        data.push_back((nibble(hex[i]) << 4) | nibble(hex[i + 1]));
    return data;
}

template<std::size_t Size>
void words(const std::string& hex, VlWide<Size>& packed) {
    require(hex.size() == Size * 8, "matrix length differs");
    for (std::size_t i = 0; i < Size; ++i)
        packed[i] = std::stoul(hex.substr(hex.size() - 8 * (i + 1), 8), nullptr, 16);
}

struct Expected {
    std::vector<uint8_t> pixels;
    unsigned size8, bits, range, offset;
};

struct Source {
    unsigned au, first_mb, slice_qp, initial_offset, prefix_size, start;
    int cb_offset, cr_offset;
    VlWide<4> i16_weights, cb_weights, cr_weights;
    VlWide<16> i8_weights;
    std::vector<uint8_t> rbsp;
    std::array<Expected, 2> macroblocks;
};

bool read(std::istream& input, Source& source) {
    if (!(input >> source.au)) return false;
    std::string matrix16, matrix8, cb, cr, rbsp, pixels;
    input >> source.first_mb >> source.slice_qp >> source.initial_offset >> source.prefix_size >> source.start >>
             source.cb_offset >> source.cr_offset >> matrix16 >> matrix8 >> cb >> cr >> rbsp;
    require(bool(input), "incomplete native slice payload");
    words(matrix16, source.i16_weights);
    words(matrix8, source.i8_weights);
    words(cb, source.cb_weights);
    words(cr, source.cr_weights);
    source.rbsp = bytes(rbsp);
    for (Expected& expected : source.macroblocks) {
        input >> expected.size8 >> expected.bits >> expected.range >> expected.offset >> pixels;
        require(bool(input), "incomplete stock macroblock and arithmetic vector");
        expected.pixels = bytes(pixels);
        require(expected.pixels.size() == 384, "wrong stock pixel block length");
    }
    return true;
}

class Replay {
    Vsony_native_pair_pixels_tb dut;

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

    void start(const Source& source) {
        require(dut.event_ready && source.prefix_size <= 18 && source.prefix_size <= source.rbsp.size(),
                "could not start a new native slice");
        for (unsigned index = 0; index < 5; ++index) dut.event_prefix[index] = 0;
        for (unsigned index = 0; index < source.prefix_size; ++index) {
            const unsigned position = source.prefix_size - index - 1;
            dut.event_prefix[position / 4] |= uint32_t(source.rbsp[index]) << (8 * (position % 4));
        }
        dut.slice_qpy = source.slice_qp;
        dut.first_mb = source.first_mb;
        dut.event_prefix_bytes = source.prefix_size;
        dut.event_cabac_start_byte = source.start;
        dut.event_prefix_last = source.prefix_size == source.rbsp.size();
        dut.cb_offset = source.cb_offset & 127;
        dut.cr_offset = source.cr_offset & 127;
        dut.i16_weights = source.i16_weights;
        dut.i8_weights = source.i8_weights;
        dut.cb_weights = source.cb_weights;
        dut.cr_weights = source.cr_weights;
        dut.event_valid = 1;
        dut.eval();
        tick();
        dut.event_valid = 0;
    }

public:
    Replay() {
        dut.clk = 0;
        dut.rst = 1;
        dut.event_valid = dut.slice_data_valid = dut.done_ready = 0;
        dut.accept_coefficients = dut.pixels_ready = 0;
        dut.eval();
        tick();
        dut.rst = 0;
        dut.eval();
    }

    unsigned run(const Source& source, unsigned gap) {
        start(source);
        unsigned sent = source.prefix_size, pending = 0, cycle = 0, last_pixels = 0;
        unsigned retired = 0, output_mb = 0, received = 0;
        bool initialized = false;
        std::array<bool, 384> covered{};
        while (true) {
            require(cycle < 30'000 + source.rbsp.size() * (gap + 1), "timed out replaying a native pixel pair");
            if (!pending && sent < source.rbsp.size() && cycle % (gap + 1) == 0) {
                pending = std::min<unsigned>(3, source.rbsp.size() - sent);
                dut.slice_data = 0;
                for (unsigned index = 0; index < pending; ++index)
                    dut.slice_data |= uint32_t(source.rbsp[sent + index]) << (8 * index);
                dut.slice_data_count = pending;
                dut.slice_data_last = sent + pending == source.rbsp.size();
            }
            dut.slice_data_valid = pending != 0;
            dut.accept_coefficients = cycle % (gap + 1) == gap;
            dut.pixels_ready = cycle % (gap + 1) == 0;
            dut.done_ready = cycle % (gap + 1) == gap;
            dut.eval();

            if (!initialized && dut.bits_read == 9) {
                require(dut.cod_range == 510 && dut.cod_offset == source.initial_offset, "wrong original CABAC seed");
                initialized = true;
            }
            if (dut.slice_data_valid && dut.slice_data_ready) {
                sent += pending;
                pending = 0;
            }
            if (dut.mb_terminate_valid) {
                require(initialized && retired < source.macroblocks.size() && !dut.mb_terminate_end,
                        "unexpected actual terminate bin");
                const Expected& expected = source.macroblocks[retired++];
                require(dut.bits_read == expected.bits && dut.cod_range == expected.range && dut.cod_offset == expected.offset,
                        "arithmetic state differs at pixel pair retirement");
            }
            if (dut.pixels_valid) {
                require(output_mb < source.macroblocks.size() && !dut.pixels_error &&
                        dut.pixels_address == source.first_mb + output_mb && dut.pixels_plane < 3,
                        "pixel block error or unexpected address");
                const auto& expected = source.macroblocks[output_mb];
                require(dut.pixels_size8 == (dut.pixels_plane == 0 && expected.size8), "unexpected output transform size");
                const unsigned block_size = dut.pixels_size8 ? 8 : 4;
                const unsigned plane_width = dut.pixels_plane ? 8 : 16;
                const unsigned plane_base = dut.pixels_plane ? 256 + (dut.pixels_plane - 1) * 64 : 0;
                require(dut.pixels_x + block_size <= plane_width && dut.pixels_y + block_size <= plane_width,
                        "output block outside its expected plane");
                for (unsigned y = 0; y < block_size; ++y) {
                    for (unsigned x = 0; x < block_size; ++x) {
                        const unsigned within = y * block_size + x;
                        const unsigned pos = plane_base + (dut.pixels_y + y) * plane_width + dut.pixels_x + x;
                        const unsigned observed = (dut.pixels[within / 4] >> (8 * (within & 3))) & 255;
                        if (observed != expected.pixels[pos])
                            throw std::runtime_error("stock mismatch at MB ordinal " + std::to_string(output_mb) +
                                                     ", plane " + std::to_string(dut.pixels_plane) + ", x " +
                                                     std::to_string(dut.pixels_x + x) + ", y " +
                                                     std::to_string(dut.pixels_y + y) + ": RTL " +
                                                     std::to_string(observed) + ", stock " + std::to_string(expected.pixels[pos]));
                        if (dut.pixels_ready) {
                            require(!covered[pos], "duplicate pixel at output");
                            covered[pos] = true;
                            ++received;
                        }
                    }
                }
                if (dut.pixels_ready && dut.pixels_last) {
                    require(received == expected.pixels.size(), "incomplete reconstructed macroblock");
                    ++output_mb;
                    received = 0;
                    covered.fill(false);
                    last_pixels = cycle + 1;
                }
            }
            const bool done = dut.done_valid && dut.done_ready;
            if (dut.done_valid)
                require(!dut.done_error && !dut.end_of_slice && output_mb == 2 && retired == 2 && sent == source.rbsp.size(),
                        "pair completion lost original pixels or source bytes");
            tick();
            ++cycle;
            if (done) return last_pixels;
        }
    }
};
}

int main(int argc, char** argv) try {
    require(argc == 3, "expected native vectors and gap count");
    std::ifstream input(argv[1]);
    require(bool(input), "could not open private pixel vectors");
    const unsigned gap = std::stoul(argv[2]);
    Replay replay;
    Source source;
    unsigned pairs = 0, shortest = std::numeric_limits<unsigned>::max(), longest = 0;
    while (read(input, source)) {
        try {
            const unsigned cycles = replay.run(source, gap);
            shortest = std::min(shortest, cycles);
            longest = std::max(longest, cycles);
        } catch (const std::exception& error) {
            throw std::runtime_error("AU " + std::to_string(source.au) + " slice " + std::to_string(source.first_mb) +
                                     ": " + error.what());
        }
        ++pairs;
    }
    require(input.eof(), "invalid end of private vectors");
    std::cout << pairs << ' ' << pairs * 2 << ' ' << pairs * 768 << ' ' << shortest << ' ' << longest << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
