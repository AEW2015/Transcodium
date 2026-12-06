#include "Vscale_encode_hd.h"
#include "verilated.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr std::size_t uhd_luma = 3840 * 2160;
constexpr std::size_t hd_luma = 1920 * 1080;
constexpr std::size_t uhd_bytes = uhd_luma * 3 / 2;
constexpr std::size_t hd_bytes = hd_luma * 3 / 2;

void tick(Vscale_encode_hd& dut) {
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
}

void frame(std::ifstream& stream, std::vector<std::uint8_t>& data) {
    stream.read(reinterpret_cast<char*>(data.data()), data.size());
    if (stream.gcount() != static_cast<std::streamsize>(data.size()))
        throw std::runtime_error("short input or golden frame");
}
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    const bool packed_luma = argc == 5 && std::string(argv[4]) == "--packed-luma";
    if (argc != 4 && !packed_luma) {
        std::cerr << "usage: Vscale_encode_hd input.nv12 golden.nv12 frame-count [--packed-luma]\n";
        return 2;
    }
    try {
        const auto frame_count = std::stoul(argv[3]);
        std::ifstream input(argv[1], std::ios::binary), golden(argv[2], std::ios::binary);
        std::ofstream obu("rtl.obu", std::ios::binary), cycles("frames.csv");
        if (!input || !golden || !obu || !cycles || frame_count == 0)
            throw std::runtime_error("cannot open files or empty frame count");
        cycles << "frame,core_cycles,coded_bytes,keyframe\n";

        Vscale_encode_hd dut;
        dut.reset = 1;
        dut.s_valid = 0;
        dut.byte_ready = 0;
        for (int cycle = 0; cycle < 4; ++cycle)
            tick(dut);
        dut.reset = 0;
        std::vector<std::uint8_t> raw(uhd_bytes), expected(hd_bytes);
        std::uint32_t random = 0x11fcc327;
        for (unsigned n = 0; n < frame_count; ++n) {
            frame(input, raw);
            frame(golden, expected);
            std::size_t offset = 0, checked = 0, emitted = 0;
            unsigned long clocks = 0;
            bool completed = false;
            while (!completed && clocks < 20000000) {
                dut.clk = 0;
                random = (random >> 1) ^ ((0U - (random & 1U)) & 0xd0000001U);
                const unsigned lanes = !packed_luma && offset < uhd_luma ? 2 : 4;
                dut.s_valid = offset < uhd_bytes;
                dut.s_data = 0;
                if (dut.s_valid)
                    for (unsigned i = 0; i < lanes; ++i)
                        dut.s_data |= std::uint32_t(raw[offset + i]) << (8 * i);
                dut.byte_ready = (random & 31U) != 0;
                dut.eval();

                if (dut.error)
                    throw std::runtime_error("RTL asserted error");
                if (dut.s_valid && dut.s_ready)
                    offset += lanes;
                if (dut.scaled_accept) {
                    if (checked + 2 > expected.size() ||
                        (dut.scaled_data & 255U) != expected[checked] ||
                        (dut.scaled_data >> 8) != expected[checked + 1])
                        throw std::runtime_error("scaler mismatch at frame " + std::to_string(n) +
                                                 ", byte " + std::to_string(checked));
                    checked += 2;
                }
                if (dut.byte_valid && dut.byte_ready) {
                    obu.put(static_cast<char>(dut.byte_data));
                    ++emitted;
                    completed = dut.byte_last;
                }
                dut.clk = 1;
                dut.eval();
                ++clocks;
            }
            if (!completed || checked != hd_bytes || offset != uhd_bytes)
                throw std::runtime_error("wrong frame boundary or timeout at " + std::to_string(n));
            cycles << n << ',' << clocks << ',' << emitted << ',' << unsigned(dut.keyframe) << '\n';
            std::cout << "HD_SCALE_ENCODE frame=" << n << " bytes=" << emitted
                      << " cycles=" << clocks << " checked=" << checked << '\n';
        }
        if (!obu || !cycles)
            throw std::runtime_error("failed to persist results");
        std::cout << "HD_SCALE_ENCODE_PASS frames=" << frame_count << '\n';
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << ex.what() << '\n';
        return 1;
    }
}
