// Post-ISP startup30 replay. Each selected source keeps its fractional line
// phase. Elide the idle time after a completed result within the frame period.
#include "Vcam8_replay.h"
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

constexpr unsigned W = 1920, H = 1088, VISIBLE = 1080, LINES = 2333;
constexpr unsigned Y = W*H, BYTES = Y*3/2;

uint64_t ticks(uint64_t line) {
    return line * 12000 * 1875 / 8400;
}

int run(int argc, char **argv) {
    Verilated::commandArgs(argc, argv);
    std::ifstream input(argv[1], std::ios::binary);
    input.exceptions(std::ios::badbit | std::ios::failbit);
    const unsigned step = std::stoul(argv[2]), service = std::stoul(argv[3]);
    const bool expect_overflow = std::stoi(argv[4]);
    std::vector<uint8_t> src(BYTES);
    Vcam8_replay d;
    auto tick = [&]() { d.clk = 1; d.eval(); };
    d.reset = 1;
    d.clk = 0;
    d.word_valid = 0;
    d.eval();
    tick();
    d.reset = 0;
    std::cout << "FIFO depth=" << d.depth << " words, input step=" << step
              << ", output service interval=" << service << std::endl;
    for (int i = 5; i < argc; ++i) {
        const unsigned frame = std::stoul(argv[i]);
        const uint64_t base = uint64_t(frame)*LINES, start = ticks(base);
        const unsigned period = ticks(base + LINES) - start;
        input.seekg(uint64_t(frame)*BYTES);
        input.read(reinterpret_cast<char *>(src.data()), BYTES);
        d.word_capture_ticks = start;
        d.word_frame_id = i-4;
        d.word_sof = d.word_eol = d.word_valid = 0;
        // Accept a command before SOF, as with prefetch enabled.
        for (int j = 0; j < 2; ++j) {
            d.clk = 0;
            d.eval();
            tick();
        }
        std::vector<uint8_t> result;
        unsigned peak = 0, peak_line = 0, stall1 = 0, stall2 = 0, row = 0;
        bool complete = false;
        for (unsigned t = 0; t < period; ++t) {
            if (start+t >= ticks(base+row+1)) ++row;
            const unsigned c = start+t-ticks(base+row), x = 2*(c/step);
            d.word_valid = row < VISIBLE && x < W && c%step == 0;
            d.word_sof = t == 0;
            d.word_eol = d.word_valid && x == W-2;
            if (d.word_valid) {
                // Repeat chroma on each input row so vertical averaging
                // recovers exactly the supplied I420 sample.
                unsigned uv = (row/2)*(W/2) + x/2, luma = row*W+x;
                d.word_data = uint32_t(src[luma]) | uint32_t(src[Y+uv]) << 8 |
                              uint32_t(src[luma+1]) << 16 | uint32_t(src[Y+Y/4+uv]) << 24;
            }
            d.byte_ready = t % service == 0;
            d.clk = 0;
            d.eval();
            if (d.request_error || d.error) throw std::runtime_error("unexpected request or encoder error");
            if (d.count > peak) {
                peak = d.count;
                peak_line = row;
            }
            stall1 += d.stall_av1;
            stall2 += d.stall_av2;
            if (d.overflow) {
                tick();
                std::cout << "frame=" << frame << " peak=" << peak << " line=" << row
                          << " request_error=" << int(d.request_error) << std::endl;
                if (!d.request_error || !expect_overflow || i != argc-1)
                    throw std::runtime_error("unexpected camera overflow or missing request_error");
                return 0;
            }
            if (d.byte_valid && d.byte_ready) {
                if (d.byte_data[2] != 8 || result.size() >= 4*1024*1024)
                    throw std::runtime_error("invalid cam8 DMA beat or result length");
                for (int j = 0; j < 8; ++j) result.push_back(d.byte_data[j/4] >> (8*(j%4)));
                complete = d.byte_last;
            }
            tick();
            if (complete) {
                if (d.count || d.request_error || d.error)
                    throw std::runtime_error("bad end of picture");
                std::ofstream out(std::to_string(frame)+".cpr8", std::ios::binary);
                out.exceptions(std::ios::badbit | std::ios::failbit);
                out.write(reinterpret_cast<const char *>(result.data()), result.size());
                out.close();
                std::cout << "frame=" << frame << " peak=" << peak << " line=" << peak_line
                          << " av1_stalls=" << stall1 << " av2_stalls=" << stall2
                          << " last_cycle=" << t << " period=" << period << std::endl;
                break;
            }
        }
        if (!complete) throw std::runtime_error("missed next frame deadline");
    }
    if (expect_overflow) throw std::runtime_error("expected camera overflow did not occur");
    return 0;
}

int main(int argc, char **argv) {
    try {
        return run(argc, argv);
    } catch (const std::exception &e) {
        std::cerr << "CAM8_TIMED_FAIL " << e.what() << std::endl;
        return 1;
    }
}
