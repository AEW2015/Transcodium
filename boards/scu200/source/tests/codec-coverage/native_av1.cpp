#include "Vcolor_hd_spatial.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

int main(int argc, char** argv) {
    try {
        if (argc != 3) return 2;
        std::ifstream raw(argv[1], std::ios::binary);
        std::ofstream av1(argv[2], std::ios::binary);
        if (!raw || !av1) throw std::runtime_error("could not open AV1 test files");

        Vcolor_hd_spatial dut;
        dut.clk = 0;
        dut.reset = 1;
        dut.pixel_valid = 0;
        dut.byte_ready = 0;
        dut.force_key = 0;
        dut.recon_address = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
        dut.reset = 0;
        std::vector<uint8_t> frame(1920 * 1080 * 3 / 2);
        unsigned pictures = 0;
        uint64_t cycle = 0;

        for (;;) {
            raw.read(reinterpret_cast<char*>(frame.data()), frame.size());
            if (raw.gcount() == 0 && raw.eof()) break;
            if (static_cast<size_t>(raw.gcount()) != frame.size())
                throw std::runtime_error("incomplete input frame");
            size_t offset = 0;
            unsigned bytes = 0;
            bool complete = false, pending = false;
            const uint64_t start = cycle;
            while (!complete && cycle - start < 4000000) {
                dut.clk = 0;
                dut.pixel_valid = offset < frame.size() && (pending || cycle % 17 != 9);
                dut.pixel_data = offset < frame.size() ? frame[offset] | (uint16_t(frame[offset + 1]) << 8) : 0;
                dut.byte_ready = cycle % 13 != 6;
                dut.eval();
                pending = dut.pixel_valid && !dut.pixel_ready;
                if (dut.pixel_valid && dut.pixel_ready) offset += 2;
                if (dut.byte_valid && dut.byte_ready) {
                    av1.put(char(dut.byte_data));
                    ++bytes;
                    complete = dut.byte_last;
                }
                if (dut.error) throw std::runtime_error("AV1 encoder signaled error");
                dut.clk = 1;
                dut.eval();
                ++cycle;
            }
            if (offset != frame.size() || !complete || !av1)
                throw std::runtime_error("incomplete AV1 frame");
            std::cout << "SCU200_NATIVE_AV1_FRAME frame=" << pictures++ << " bytes=" << bytes
                      << " cycles=" << cycle - start << '\n';
        }
        dut.final();
        if (!pictures) throw std::runtime_error("empty AV1 replay");
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
