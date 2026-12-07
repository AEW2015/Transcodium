#include "Vav1_dc_gop1080_two_stream.h"

#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string_view>
#include <vector>

namespace {
constexpr unsigned PictureBytes = 1920 * 1080 * 3 / 2;
constexpr unsigned InputBytes = AV1_INPUT_BYTES;
using Encoder = Vav1_dc_gop1080_two_stream;

void require(bool correct, const char* message) {
    if (!correct) throw std::runtime_error(message);
}

struct Harness {
    Encoder dut;
    std::uint64_t cycles = 0;
    std::mt19937 rng{692054};

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    void reset() {
        dut.rst = 1;
        dut.clk = 0;
        dut.pixel_valid = 0;
        dut.frame_start_valid = dut.stream_reset_valid = dut.byte_ready = 0;
        dut.eval();
        tick();
        dut.rst = 0;
        dut.eval();
        require(dut.frame_start_ready && !dut.pixel_ready && !dut.byte_valid,
                "global reset did not empty the shared encoder");
    }

    void frame(unsigned stream, unsigned sequence, const std::vector<std::uint8_t>& input,
               bool reset_other, std::ostream& output) {
        dut.frame_stream = stream;
        dut.frame_start_valid = 1;
        dut.eval();
        require(dut.frame_start_ready, "new context was blocked after previous byte-last");
        const auto start = cycles;
        tick();
        dut.frame_start_valid = 0;
        unsigned sent = 0, encoded = 0;
        bool offering = false, held = false;
        std::uint8_t previous_byte = 0;
        bool previous_last = false;
        for (unsigned cycle = 0; cycle < 5 * PictureBytes / InputBytes; ++cycle) {
            offering |= sent < input.size() && (!stream || rng() % 11 != 0);
            dut.pixel_valid = offering;
            if (offering) {
                std::uint32_t payload = 0;
                for (unsigned byte = 0; byte < InputBytes; ++byte) {
                    payload |= std::uint32_t(input.at(sent + byte)) << (8 * byte);
                }
                dut.pixel = payload;
            }
            dut.byte_ready = rng() % 7 != 0;
            const bool reject_active_reset = reset_other && cycle == 1000;
            const bool accept_other_reset = reset_other && cycle == 1001;
            dut.stream_reset_valid = reject_active_reset || accept_other_reset;
            dut.stream_reset_id = accept_other_reset ? 1 - stream : stream;
            dut.eval();
            if (dut.error || dut.frame_start_ready) {
                std::cerr << "stream=" << stream << " sequence=" << sequence << " cycle=" << cycle
                          << " input_bytes=" << sent << " output_bytes=" << encoded << '\n';
                require(!dut.error, "AV1 range writer error");
                require(!dut.frame_start_ready, "context admission allowed during an active frame");
            }
            if (reject_active_reset) require(!dut.stream_reset_ready, "active frame allowed an unsafe local reset");
            if (accept_other_reset) {
                require(dut.stream_reset_ready, "inactive context reset blocked behind the active stream");
                std::cout << "reset\t" << 1 - stream << '\t' << stream << '\t' << cycles << '\n';
                require(dut.pixel_ready && dut.pixel_valid, "active stream did not accept pixels while B reset");
            }
            if (dut.pixel_valid && dut.pixel_ready) {
                sent += InputBytes;
                offering = false;
            }
            if (held) require(dut.byte_valid && dut.byte_data == previous_byte && dut.byte_last == previous_last,
                              "shared output changed under backpressure");
            held = dut.byte_valid && !dut.byte_ready;
            previous_byte = dut.byte_data;
            previous_last = dut.byte_last;
            bool done = false;
            if (dut.byte_valid && dut.byte_ready) {
                require(dut.byte_stream == stream, "output retired under another stream's identity");
                output.put(static_cast<char>(dut.byte_data));
                ++encoded;
                done = dut.byte_last;
            }
            tick();
            if (done) {
                require(sent == input.size() && output.good(), "incomplete surface or capture at completion");
                std::cout << "frame\t" << stream << '\t' << sequence << '\t' << start << '\t' << cycles << '\t'
                          << encoded << '\n';
                return;
            }
        }
        throw std::runtime_error("shared encoder watchdog");
    }
};
}

int main(int argc, char** argv) try {
    require(argc == 6, "usage: Vav1_dc_gop1080_two_stream A.i420 B.i420 A.obu B.obu normal|reset");
    std::array<std::ifstream, 2> inputs{std::ifstream(argv[1], std::ios::binary), std::ifstream(argv[2], std::ios::binary)};
    std::array<std::ofstream, 2> outputs{std::ofstream(argv[3], std::ios::binary), std::ofstream(argv[4], std::ios::binary)};
    const std::string_view mode(argv[5]);
    require(mode == "normal" || mode == "reset", "unknown replay mode");
    for (unsigned i = 0; i < 2; ++i) require(inputs[i].good() && outputs[i].good(), "could not open fixtures or outputs");
    Harness bench;
    bench.reset();
    std::vector<std::uint8_t> picture(PictureBytes);
    for (unsigned sequence = 0;; ++sequence) {
        if (inputs[0].peek() == EOF) {
            require(sequence >= 3 && inputs[1].peek() == EOF, "fixtures must contain equal picture counts of at least three");
            return 0;
        }
        for (unsigned stream = 0; stream < 2; ++stream) {
            auto& input = inputs[stream];
            input.read(reinterpret_cast<char*>(picture.data()), picture.size());
            require(input.gcount() == PictureBytes, "truncated or missing visible surface");
            bench.frame(stream, sequence, picture, mode == "reset" && sequence == 2 && stream == 0, outputs[stream]);
        }
    }
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
