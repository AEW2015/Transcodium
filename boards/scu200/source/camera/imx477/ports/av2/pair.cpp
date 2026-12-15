// Exercise the selected stage's cam7 adapter and actual AV2 encoder.
// PCIe and software are downstream of these 68-bit beats.
#include "Vstream_pair.h"
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

int main(int argc, char **argv) {
    Verilated::commandArgs(argc, argv);
    std::ifstream in("input.i420", std::ios::binary);
    in.exceptions(std::ios::badbit | std::ios::failbit);
    Vstream_pair d;
    d.reset = 1;
    d.pattern = 0;
    d.clk = 0;
    d.eval();
    auto tick = [&]() { d.clk = 1; d.eval(); };
    tick();
    d.reset = 0;
    unsigned seed = 0x477, count = 0;
    constexpr unsigned area = 1920*1088;
    std::vector<uint8_t> raw(area*3/2);
    while (in.peek() != EOF) {
        in.read(reinterpret_cast<char *>(raw.data()), raw.size());
        std::ofstream out(std::to_string(count)+".cpr7", std::ios::binary);
        out.exceptions(std::ios::badbit | std::ios::failbit);
        d.source_frame_id = 100 + count;
        d.source_capture_ticks = uint64_t(6249107) * count + 321;
        d.source_valid = 0;
        d.source_good = 0;
        unsigned cycle = 0, stalls = 0, pixels = 0, bytes = 0;
        bool held = false, done = false, verdict = false;
        uint64_t previous = 0;
        unsigned control = 0;
        auto step = [&]() {
            if (++cycle > 8000000) throw std::runtime_error("timeout");
            seed ^= seed << 13;
            seed ^= seed >> 17;
            seed ^= seed << 5;
            d.byte_ready = (seed & 3) && cycle % 8192 >= 512;
            d.clk = 0;
            d.eval();
            if (d.error) throw std::runtime_error("pair error");
            if (d.source_ready && d.source_valid) verdict = true;
            bool take = d.pixel_valid && d.pixel_ready;
            pixels += take;
            const uint64_t beat = (uint64_t(d.byte_data[1]) << 32) | d.byte_data[0];
            const unsigned flags = d.byte_data[2] | d.byte_last << 4 | d.byte_key << 5;
            if (held && (!d.byte_valid || beat != previous || flags != control))
                throw std::runtime_error("stalled paired word changed");
            previous = beat;
            control = flags;
            held = d.byte_valid && !d.byte_ready;
            stalls += held;
            if (d.byte_valid && d.byte_ready) {
                if (d.byte_data[2] != 8 || d.byte_key != (count == 0))
                    throw std::runtime_error("bad paired width or key");
                for (int i = 0; i < 8; ++i) out.put(char(beat >> (8*i)));
                bytes += 8;
                done = d.byte_last;
                if (done && (!verdict || pixels != raw.size()/4))
                    throw std::runtime_error("early footer");
            }
            tick();
            return take;
        };
        auto send = [&](unsigned plane, unsigned x, unsigned y) {
            const unsigned off = plane == 0 ? 1920*y+x :
                                 area+(plane-1)*area/4+960*y+x;
            d.pixel_valid = 1;
            d.pixel_x = x;
            d.pixel_y = y;
            d.pixel_plane = plane;
            d.pixel_data = 0;
            for (int i = 0; i < 4; ++i)
                d.pixel_data |= uint32_t(raw[off+i]) << (8*i);
            while (!step()) {}
        };
        for (unsigned y = 0; y < 1080; ++y) {
            for (unsigned x = 0; x < 1920; x += 4) {
                send(0,x,y);
                if ((y & 1) && (x & 4)) {
                    send(1,(x-4)/2,y/2);
                    send(2,(x-4)/2,y/2);
                }
            }
        }
        for (unsigned p = 0; p < 3; ++p) {
            const unsigned sub = p ? 2 : 1;
            for (unsigned y = 1080/sub; y < 1088/sub; ++y)
                for (unsigned x = 0; x < 1920/sub; x += 4) send(p,x,y);
        }
        d.pixel_valid = 0;
        d.source_valid = d.source_good = 1;
        while (!done) {
            step();
            if (verdict) d.source_valid = d.source_good = 0;
        }
        if (!stalls) throw std::runtime_error("no backpressure coverage");
        out.close();
        std::cout << "cam7 frame=" << count << " bytes=" << bytes
                  << " cycles=" << cycle << " stalled=" << stalls << std::endl;
        ++count;
    }
    d.final();
    return count ? 0 : 1;
}
