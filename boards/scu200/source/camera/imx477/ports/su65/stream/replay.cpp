// Drive real padded frames through the core, including a producer faster than
// the strip ring can accept, and an output pause long enough to fill it.
#include "Vsu65_av1_stream.h"
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <vector>

constexpr unsigned Y = 1920*1088, RAW = Y*3/2;

struct Test {
    Vsu65_av1_stream dut;
    unsigned cycle, bytes, first, held, stalls, blocked;
    bool stalled, finished, reject;
    std::ofstream out;

    void check(bool ok, const char *what) {
        if (!ok) {
            std::cerr << what << " at " << cycle << ", bytes=" << bytes << std::endl;
            std::exit(1);
        }
    }
    void init(bool bad) {
        cycle = bytes = stalls = blocked = first = 0;
        stalled = finished = false;
        reject = bad;
        dut.pixel_valid = dut.source_valid = dut.reset = 0;
        dut.source_good = 1;
    }
    bool tick(bool ready = true) {
        check(++cycle < 12000000, "timeout");
        dut.byte_ready = ready && (cycle % 11 > 2);
        dut.clk = 0;
        dut.eval();
        bool input = dut.pixel_valid && dut.pixel_ready;
        if (dut.pixel_valid && !dut.pixel_ready) blocked++;
        if (!dut.reset) {
            unsigned beat = (dut.byte_first << 10) | (dut.byte_abort << 9) |
                            (dut.byte_last << 8) | dut.byte_data;
            check(!stalled || (dut.byte_valid && held == beat), "unstable stalled beat");
            stalled = dut.byte_valid && !dut.byte_ready;
            if (stalled) { held = beat; stalls++; }
            check(!dut.source_ready || dut.source_valid, "early retirement");
            if (dut.byte_valid && dut.byte_ready) {
                check(!finished && dut.byte_first == !bytes, "bad first marker");
                if (!bytes) first = cycle;
                if (dut.byte_abort) check(reject && dut.byte_last, "unexpected abort");
                else {
                    if (!reject) out.put(dut.byte_data);
                    bytes++;
                }
                if (dut.byte_last) {
                    check(dut.source_valid && dut.source_ready && reject == dut.byte_abort,
                          "bad completion");
                    finished = true;
                }
            }
        }
        dut.clk = 1;
        dut.eval();
        return input;
    }
    void end(bool good, bool pause = false) {
        dut.pixel_valid = 0;
        dut.source_valid = 1;
        dut.source_good = good;
        if (pause) for (unsigned n=0; n<79; n++) tick(false);
        while (!finished) tick();
        dut.source_valid = 0;
    }
    void faults() {
        init(true);
        dut.reset = 1;
        tick(); tick();
        dut.reset = 0;
        end(false, true); // lost SOF before any pixel
        init(true);
        dut.pixel_plane = dut.pixel_y = 0;
        dut.pixel_x = 4; // skipped word, even if producer claims success
        dut.pixel_valid = 1;
        check(tick(), "malformed word timeout");
        end(true);
        init(true);
        end(true); // incomplete even though the camera claimed success
    }
    void frame(int i, const std::vector<unsigned char>& src, bool early_fault = false) {
        init(early_fault);
        bool burst = i == 1 && !early_fault;
        if (!reject) {
            out.exceptions(std::ios::badbit | std::ios::failbit);
            out.open("frame-" + std::to_string(i) + ".tile", std::ios::binary);
        }
        // Pace frame 0 with the diagnostic line period. On frame 1 flood
        // input, stop output, then let both handshakes make forward progress.
        for (unsigned y=0; y<1088; y++) {
            if (!burst && y < 1080) while (cycle < y*2679) tick();
            for (unsigned p=0; p<3; p++) {
                if (p && !(y & 1)) continue;
                unsigned width = p ? 960 : 1920;
                unsigned row = p ? y/2 : y;
                unsigned base = p ? (p == 1 ? Y : Y*5/4) : 0;
                dut.pixel_plane = p;
                dut.pixel_y = row;
                for (unsigned x=0; x<width; x+=4) {
                    dut.pixel_x = x;
                    auto ptr = src.data() + base + width*row + x;
                    dut.pixel_data = ptr[0] | (ptr[1]<<8) | (ptr[2]<<16) | (unsigned(ptr[3])<<24);
                    dut.pixel_valid = 1;
                    while (!tick(!burst || cycle > 125000)) {}
                }
                dut.pixel_valid = 0;
            }
            if (early_fault && y == 65) {
                check(bytes > 0, "no early bytes to cancel");
                end(false, true);
                return;
            }
        }
        unsigned final_pixel = cycle;
        end(true);
        check(first < final_pixel && stalls && (!burst || blocked), "insufficient overlap/stalls");
        out.close();
        std::cout << "frame=" << i << " burst=" << burst << " first=" << first
                  << " input_end=" << final_pixel << " last=" << cycle << " bytes=" << bytes
                  << " output_stall=" << stalls << " input_stall=" << blocked << std::endl;
    }
};

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    Test test;
    test.faults();
    std::ifstream input("rtl.i420", std::ios::binary);
    std::vector<unsigned char> src(RAW);
    for (int i=0; input.read(reinterpret_cast<char*>(src.data()), RAW); i++) {
        if (i==0) test.frame(i, src, true);
        test.frame(i, src);
    }
}
