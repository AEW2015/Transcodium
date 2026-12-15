// Two or more full 30 Hz RAW12 periods, including the last blanking interval.
#include "Vpattern_top.h"
#include <array>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

constexpr uint64_t period = 6250000;
constexpr uint64_t last_raw_tick = 1079 * 2679 + 2026;

int main(int argc, char **argv) {
    Verilated::commandArgs(argc, argv);
    const std::string mode(argv[2]);
    const unsigned skip = mode == "nominal" ? 0 : 1;
    const unsigned frames = std::stoul(argv[1]) + skip;
    Vpattern_top dut;
    constexpr unsigned y_size = 1920 * 1088;
    const std::array<unsigned, 3> sizes = {y_size, y_size / 4, y_size / 4};
    const unsigned base[3] = {0, y_size, y_size * 5 / 4};
    std::array<unsigned, 3> offset = {};
    std::vector<char> pixels(y_size * 3 / 2);
    std::ofstream raw("rtl.i420", std::ios::binary);
    raw.exceptions(std::ios::badbit | std::ios::failbit);
    uint64_t first = 0;
    unsigned frame = 0, bytes = 0, stalls = 0, held = 0;
    bool stalled = false, saw_error = false, stalled_abort = false;
    std::ofstream out;
    out.exceptions(std::ios::badbit | std::ios::failbit);

    for (uint64_t cycle = 0; cycle < 16 + frames * period; ++cycle) {
        dut.clk = 0;
        const bool reset_midframe = mode == "--reset" && cycle == 200000;
        dut.reset = cycle < 16 || reset_midframe;
        const bool discard = frame < skip;
        // Stop the sink after eight bytes. Either pulse a synchronous codec
        // reset, or fill both buffers, release one byte and stall abort.
        dut.byte_ready = discard && bytes >= 8 ?
                         (cycle == 650000 || cycle > 650005) : cycle % 127 >= 4;
        dut.eval();
        if (reset_midframe) {
            if (!stalled || bytes != 8 || dut.error) {
                std::cerr << "Expected a stalled output beat before reset" << std::endl;
                return 1;
            }
            std::cout << "id=" << dut.source_frame_id << " reset=" << cycle - 16
                      << " discarded_bytes=" << bytes << " stalls=" << stalls << std::endl;
            ++frame;
            offset = {};
            bytes = stalls = 0;
            stalled = false;
        } else if (!dut.reset) {
            const uint64_t tick = cycle - 16;
            const uint64_t elapsed = tick - frame * period;
            auto check = [&](bool ok, const char *why) {
                if (!ok) {
                    std::cerr << "tick=" << tick << " frame=" << frame
                              << " bytes=" << bytes << " " << why << std::endl;
                    std::exit(1);
                }
            };
            if (discard && mode == "--overflow") saw_error |= dut.error && cycle < 650000;
            else check(!dut.error && !dut.byte_abort, "frame error or abort");
            if (dut.write_pixel) {
                const unsigned p = dut.plane, width = p ? 960 : 1920;
                check(p < 3 && dut.x < width && offset[p] < sizes[p] &&
                      offset[p] == dut.y * width + dut.x, "out-of-order ISP word");
                for (int j = 0; j < 4; ++j)
                    pixels[base[p] + offset[p]++] = char(dut.data >> (8 * j));
            }
            const unsigned beat = dut.byte_data | (dut.byte_first << 8) |
                                  (dut.byte_last << 9) | (dut.byte_abort << 10);
            if (stalled) check(dut.byte_valid && beat == held, "changed while stalled");
            held = beat;
            stalled = dut.byte_valid && !dut.byte_ready;
            if (dut.byte_valid) {
                check(elapsed < period, "byte outside its source frame");
                check(dut.source_frame_id == frame + 1 &&
                      dut.source_capture_ticks == frame * period, "lost frame or wrong timestamp");
                check(dut.byte_first == (bytes == 0), "bad first flag");
                if (stalled) {
                    ++stalls;
                    stalled_abort |= dut.byte_abort;
                } else if (dut.byte_abort) {
                    check(discard && saw_error && dut.byte_last && dut.error &&
                          stalled_abort && bytes == 9, "expected stalled data, then abort");
                    std::cout << "id=" << dut.source_frame_id << " abort=" << elapsed
                              << " discarded_bytes=" << bytes << " stalls=" << stalls << std::endl;
                    ++frame;
                    offset = {};
                    bytes = stalls = 0;
                } else {
                    if (!bytes) {
                        first = elapsed;
                        check(first < last_raw_tick, "output waited for full frame");
                        if (!discard)
                            out.open("frame-" + std::to_string(frame - skip) + ".tile", std::ios::binary);
                    }
                    if (!discard) out.put(char(dut.byte_data));
                    ++bytes;
                    if (dut.byte_last) {
                        check(!discard && elapsed >= last_raw_tick, "unexpected last byte");
                        check(stalls > 0, "no output backpressure exercised");
                        check(offset == sizes, "incomplete image");
                        raw.write(pixels.data(), pixels.size());
                        offset = {};
                        out.close();
                        std::cout << "id=" << dut.source_frame_id << " capture=" << dut.source_capture_ticks
                                  << " first=" << first << " last=" << elapsed << " bytes=" << bytes
                                  << " stalls=" << stalls << std::endl;
                        ++frame;
                        bytes = stalls = 0;
                    }
                }
            }
            check((tick + 1) / period <= frame, "did not finish before next SOF");
        }
        dut.clk = 1;
        dut.eval();
    }
    raw.close();
    dut.final();
    return frame != frames;
}
