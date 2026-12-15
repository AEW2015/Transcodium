// Simulate the unpausable YUYV source for three 1080p pictures. Exercise the
// internal byte handshake while the physical camera wrapper ties ready high.
#include "Vingress_anchor.h"
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <string>

int main(int argc, char **argv) {
    Verilated::commandArgs(argc,argv);
    constexpr unsigned period = 6250000, line = 2679;
    constexpr unsigned final_word = 1079 * line + 1918;
    Vingress_anchor dut;
    dut.reset = 1;
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
    dut.reset = 0;
    for (unsigned frame = 0; frame < 3; ++frame) {
        std::ofstream out;
        out.exceptions(std::ios::badbit | std::ios::failbit);
        out.open("frame-" + std::to_string(frame) + ".tile", std::ios::binary);
        bool held = false, done = false;
        unsigned previous = 0, bytes = 0, stalls = 0;
        dut.word_frame_id = frame + 1;
        dut.word_capture_ticks = uint64_t(frame) * period;
        for (unsigned t = 0; t < period; ++t) {
            auto check = [&](bool ok, const char *msg) {
                if (!ok) {
                    std::cerr << "frame=" << frame << " tick=" << t << " " << msg << std::endl;
                    std::exit(1);
                }
            };
            const unsigned y = t/line, c = t%line, x = c>>1;
            dut.word_valid = y < 1080 && x < 960 && !(c&1);
            dut.word_sof = dut.word_valid && !t;
            dut.word_eol = dut.word_valid && x == 959;
            // A 128x128 square on a neutral background, visible in frame 1.
            bool bright = frame == 1 && x >= 128 && x < 192 && y >= 256 && y < 384;
            dut.word_data = bright ? 0x80a080a0 : 0x80808080;
            dut.byte_ready = t%11 >= 3;
            dut.clk = 0;
            dut.eval();
            check(!dut.error && !dut.overrun, "ingress error");
            unsigned beat = (dut.byte_key<<11) | (dut.byte_first<<10) |
                            (dut.byte_abort<<9) | (dut.byte_last<<8) | dut.byte_data;
            check(!held || (dut.byte_valid && previous == beat), "changed stalled beat");
            previous = beat;
            held = dut.byte_valid && !dut.byte_ready;
            stalls += held;
            if (dut.byte_valid) {
                check(!done && !dut.byte_abort && dut.byte_first == (bytes == 0), "bad boundary");
                check(dut.source_frame_id == frame+1 &&
                      dut.source_capture_ticks == uint64_t(frame)*period, "bad metadata");
                check(dut.byte_key == (frame == 0), "bad key flag");
                if (dut.byte_ready) {
                    check(bytes || t < final_word, "no output during capture");
                    out.put(dut.byte_data);
                    ++bytes;
                    if (dut.byte_last) {
                        check(t >= final_word, "early completion");
                        check(dut.moving == (frame == 1 ? 64 : 0), "bad changed-block count");
                        done = true;
                    }
                }
            }
            dut.clk = 1;
            dut.eval();
            if (frame == 2 && done) break;
        }
        if (!done || !stalls) {
            std::cerr << "missing completion or stalled transfer" << std::endl;
            return 1;
        }
        out.close();
        std::cout << "frame=" << frame << " bytes=" << bytes << " stalls=" << stalls << std::endl;
    }
    dut.final();
}
