#include "Vavc_uhd_inter_first_predict.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {
constexpr std::array<unsigned, 3> width{3840, 1920, 1920};
constexpr std::array<unsigned, 3> height{2160, 1080, 1080};
constexpr std::array<unsigned, 3> offset{0, 3840 * 2160, 3840 * 2160 + 1920 * 1080};
constexpr unsigned handle = 0x3124;

void check(bool pass, std::string_view failure) {
    if (!pass) throw std::runtime_error(std::string(failure));
}

std::vector<uint8_t> frames(const char* path) {
    std::ifstream file(path, std::ios::binary);
    check(bool(file), "could not open the verified I420 reference");
    std::vector<uint8_t> image((std::istreambuf_iterator<char>(file)), std::istreambuf_iterator<char>());
    check(image.size() == 12441600, "reference frame size is not UHD I420");
    return image;
}

unsigned nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    check(c >= 'a' && c <= 'f', "invalid predicted sample hex");
    return c - 'a' + 10;
}

bool read_case(std::istream& input, unsigned& au, int& mv_x, int& mv_y, std::array<uint8_t, 384>& expected) {
    std::string hex;
    if (!(input >> au)) return false;
    input >> mv_x >> mv_y >> hex;
    check(bool(input) && hex.size() == 2 * expected.size(), "invalid predicted native macroblock");
    for (unsigned index = 0; index < expected.size(); ++index)
        expected[index] = (nibble(hex[2 * index]) << 4) | nibble(hex[2 * index + 1]);
    return true;
}

int floor_div(int value, int unit) {
    return value >= 0 ? value / unit : -((-value + unit - 1) / unit);
}

struct Position {
    unsigned plane, x, y;
};

Position position(unsigned index) {
    if (index < 256) return {0, index % 16, index / 16};
    index -= 256;
    return {1 + index / 64, index % 8, (index / 8) % 8};
}

class Predictor {
    Vavc_uhd_inter_first_predict dut;

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

    void start(int mv_x, int mv_y) {
        dut.eval();
        check(dut.start_ready, "predictor is busy");
        dut.origin_x = dut.origin_y = 0;
        dut.reference_handle = handle;
        dut.mv_x_qpel = mv_x;
        dut.mv_y_qpel = mv_y;
        dut.start_valid = 1;
        dut.eval();
        tick();
        dut.start_valid = 0;
    }

public:
    Predictor() {
        dut.clk = 0;
        dut.reset = 1;
        dut.start_valid = dut.fetch_ready = dut.fetch_response_valid = dut.fetch_response_error = dut.out_ready = 0;
        dut.eval();
        tick();
        dut.reset = 0;
        dut.eval();
    }

    std::array<unsigned, 2> predict(const std::vector<uint8_t>& reference, int mv_x, int mv_y,
                                    const std::array<uint8_t, 384>& expected, unsigned gap) {
        start(mv_x, mv_y);
        bool pending = false;
        unsigned deliver_at = 0, fetches = 0, clamps = 0, tap = 0, pos = 0;
        uint8_t response_sample = 0;
        for (unsigned cycle = 0; pos < expected.size(); ++cycle) {
            check(cycle < 150000, "native inter predictor timed out");
            dut.fetch_ready = cycle % (gap + 1) == 0;
            dut.fetch_response_valid = pending && cycle >= deliver_at;
            dut.fetch_response_pixel = response_sample;
            dut.fetch_response_error = 0;
            dut.out_ready = cycle % (gap + 1) == gap;
            dut.eval();

            const auto [plane, x, y] = position(pos);
            const bool luma = plane == 0;
            const int units = luma ? 4 : 8;
            const unsigned taps = luma ? ((mv_x % units || mv_y % units) ? 6 : 1)
                                       : ((mv_x % units || mv_y % units) ? 2 : 1);
            if (dut.fetch_valid && dut.fetch_ready) {
                check(!pending && tap < taps * taps, "predictor requested an extra tap or multiple outstanding reads");
                const int anchor_x = static_cast<int>(x) + floor_div(mv_x, units);
                const int anchor_y = static_cast<int>(y) + floor_div(mv_y, units);
                const int first = taps == 6 ? -2 : 0;
                const int tap_x = anchor_x + static_cast<int>(tap % taps) + first;
                const int tap_y = anchor_y + static_cast<int>(tap / taps) + first;
                const unsigned source_x = std::clamp(tap_x, 0, int(width[plane] - 1));
                const unsigned source_y = std::clamp(tap_y, 0, int(height[plane] - 1));
                check(dut.fetch_handle == handle && dut.fetch_plane == plane && dut.fetch_x == source_x &&
                      dut.fetch_y == source_y, "reference address or signed coordinate clamp differs");
                clamps += int(source_x) != tap_x || int(source_y) != tap_y;
                response_sample = reference[offset[plane] + source_y * width[plane] + source_x];
                deliver_at = cycle + 1 + (gap ? fetches % (gap + 1) : 0);
                pending = true;
                ++tap;
                ++fetches;
            }
            if (dut.fetch_response_valid && dut.fetch_response_ready) {
                check(pending, "unexpected reference response retirement");
                pending = false;
            }
            if (dut.out_valid) {
                check(!pending && tap == taps * taps && !dut.out_error, "prediction retired incomplete taps");
                check(dut.out_plane == plane && dut.out_x == x && dut.out_y == y &&
                      dut.out_last == (pos + 1 == expected.size()), "output position or final marker differs");
                if (dut.out_pixel != expected[pos])
                    throw std::runtime_error("stock pre-residual prediction value differs at flattened sample " +
                                             std::to_string(pos));
                if (dut.out_ready) {
                    ++pos;
                    tap = 0;
                }
            }
            tick();
        }
        return {fetches, clamps};
    }

    void errors() {
        start(1, 0);
        dut.out_ready = 1;
        dut.eval();
        check(dut.out_valid && dut.out_last && dut.out_error && !dut.fetch_valid, "unsupported luma phase escaped");
        tick();

        start(0, 0);
        dut.fetch_ready = 1;
        dut.fetch_response_valid = 0;
        dut.eval();
        check(dut.fetch_valid, "missing fetch in directed error recovery");
        tick();
        dut.fetch_response_valid = dut.fetch_response_error = 1;
        dut.eval();
        check(dut.fetch_response_ready, "fetch error was not accepted");
        tick();
        dut.fetch_response_valid = dut.fetch_response_error = 0;
        dut.eval();
        check(dut.out_valid && dut.out_last && dut.out_error, "fetch error did not terminate the predictor");
        tick();
        check(dut.start_ready, "predictor did not recover from errors");
    }
};
}

int main(int argc, char** argv) try {
    check(argc == 4, "expected original I420 reference, predictor vectors, and stall count");
    const auto reference = frames(argv[1]);
    std::ifstream vector_file(argv[2]);
    check(bool(vector_file), "could not open original predictor vectors");
    const unsigned gap = std::stoul(argv[3]);
    Predictor dut;
    dut.errors();
    unsigned au;
    int mv_x, mv_y;
    std::array<uint8_t, 384> expected{};
    while (read_case(vector_file, au, mv_x, mv_y, expected)) {
        try {
            const auto [fetches, clamps] = dut.predict(reference, mv_x, mv_y, expected, gap);
            std::cout << au << ' ' << expected.size() << ' ' << fetches << ' ' << clamps << '\n';
        } catch (const std::exception& error) {
            throw std::runtime_error("native AU " + std::to_string(au) + ": " + error.what());
        }
    }
    check(vector_file.eof(), "unexpected trailing predictor data");
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
