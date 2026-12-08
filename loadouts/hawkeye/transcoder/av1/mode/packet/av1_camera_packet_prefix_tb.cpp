#include "Vav1_camera_packet_prefix.h"
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

static void tick(Vav1_camera_packet_prefix& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static void reset(Vav1_camera_packet_prefix& dut) {
    dut.rst = 1;
    dut.eval();
    tick(dut);
    dut.rst = 0;
    dut.eval();
}

static void start(Vav1_camera_packet_prefix& dut) {
    if (!dut.start_ready) throw std::runtime_error("packet start unavailable");
    dut.start_valid = 1;
    dut.eval();
    tick(dut);
    dut.start_valid = 0;
}

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    std::ifstream fixture(argv[1], std::ios::binary);
    std::ofstream capture(argv[2], std::ios::binary);
    if (!fixture || !capture) return 2;
    Vav1_camera_packet_prefix dut;
    reset(dut);
    start(dut);
    dut.out_ready = 1;
    dut.eval();
    tick(dut);
    reset(dut);
    unsigned packets = 0, stalls = 0;
    while (fixture.peek() != std::char_traits<char>::eof()) {
        uint32_t size = 0;
        for (unsigned shift = 0; shift < 32; shift += 8) {
            const int byte = fixture.get();
            if (byte < 0) throw std::runtime_error("incomplete fixture length");
            size |= static_cast<uint32_t>(byte) << shift;
        }
        if (!size || size >= 64 * 1024) throw std::runtime_error("bad fixture packet length");
        std::vector<char> frame(size);
        if (!fixture.read(frame.data(), size)) throw std::runtime_error("incomplete fixture frame");
        start(dut);
        unsigned read = 0, written = 0;
        bool previous_stall = false, offered = false;
        uint8_t previous_byte = 0;
        bool previous_last = false;
        for (unsigned cycle = 0; cycle < 4 * size + 100; ++cycle) {
            offered = offered || (read < size && cycle % 11 != 0);
            dut.frame_valid = offered;
            dut.frame_byte = read < size ? static_cast<uint8_t>(frame[read]) : 0;
            dut.frame_last = read + 1 == size;
            dut.out_ready = cycle % 7 > 1;
            dut.eval();
            if (previous_stall && (!dut.out_valid || dut.out_byte != previous_byte || dut.out_last != previous_last))
                throw std::runtime_error("stalled output changed");
            previous_stall = dut.out_valid && !dut.out_ready;
            previous_byte = dut.out_byte;
            previous_last = dut.out_last;
            stalls += previous_stall;
            if (dut.frame_valid && dut.frame_ready) {
                ++read;
                offered = false;
            }
            const bool complete = dut.out_valid && dut.out_ready && dut.out_last;
            if (dut.out_valid && dut.out_ready) {
                capture.put(static_cast<char>(dut.out_byte));
                ++written;
            }
            tick(dut);
            if (complete) break;
        }
        if (!dut.start_ready || read != size || written != size + 15)
            throw std::runtime_error("packet boundaries changed");
        ++packets;
    }
    if (!capture || !packets || !stalls) return 1;
    std::cout << packets << ' ' << stalls << '\n';
}
