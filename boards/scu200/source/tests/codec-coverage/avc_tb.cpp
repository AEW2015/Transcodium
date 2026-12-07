#ifdef AVC_DECODE
#include "Vavc_pcm_decode.h"
using Dut = Vavc_pcm_decode;
#else
#include "Vavc_pcm_encode.h"
using Dut = Vavc_pcm_encode;
#endif

#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <vector>

namespace {

using Bytes = std::vector<uint8_t>;
constexpr std::size_t picture_samples = 120 * 68 * 384;

Bytes load(const char* path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error("could not open fixture");
    return {std::istreambuf_iterator<char>(input), {}};
}

void tick(Dut& dut) {
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
}

void reset(Dut& dut) {
    dut.reset = 1;
    dut.in_valid = 0;
    dut.out_ready = 0;
    tick(dut);
    dut.reset = 0;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc < 3) return 2;
        std::ofstream output(argv[1], std::ios::binary);
        if (!output) throw std::runtime_error("could not open output");
        Dut dut;
        reset(dut);

#ifdef AVC_DECODE
        dut.in_valid = 1;
        dut.in_last = 1;
        dut.in_data = 0;
        tick(dut);
        if (!dut.error) throw std::runtime_error("decoder accepted truncated prefix");
        reset(dut);
#endif

        uint64_t cycle = 0;
        for (int arg = 2; arg < argc; ++arg) {
            const auto input = load(argv[arg]);
#ifdef AVC_DECODE
            const std::size_t pictures = 1;
#else
            if (input.size() % picture_samples) throw std::runtime_error("incomplete input picture");
            const std::size_t pictures = input.size() / picture_samples;
#endif
            if (!pictures || input.empty()) throw std::runtime_error("empty test input");
            const uint64_t start = cycle;
            std::size_t position = 0, written = 0, completed = 0;
            bool pending = false, output_stalled = false;
            uint8_t held_data = 0;
            while (completed < pictures && cycle - start < input.size() * 4 + 1000) {
                dut.clk = 0;
                dut.in_valid = position < input.size() && (pending || cycle % 19 != 4);
                dut.in_data = position < input.size() ? input[position] : 0;
                dut.out_ready = cycle % 11 != 3;
#ifdef AVC_DECODE
                dut.in_last = position + 1 == input.size();
#endif
                dut.eval();
                if (output_stalled && (!dut.out_valid || dut.out_data != held_data))
                    throw std::runtime_error("AVC output changed under backpressure");
                output_stalled = dut.out_valid && !dut.out_ready;
                held_data = dut.out_data;
                pending = dut.in_valid && !dut.in_ready;
                if (dut.in_valid && dut.in_ready) ++position;
                if (dut.out_valid && dut.out_ready) {
                    output.put(char(dut.out_data));
                    ++written;
#ifndef AVC_DECODE
                    if (dut.out_last) ++completed;
#endif
                }
                dut.clk = 1;
                dut.eval();
#ifdef AVC_DECODE
                if (dut.error) throw std::runtime_error("AVC diagnostic decoder rejected the packet");
                if (dut.picture_done) ++completed;
#endif
                ++cycle;
            }
            if (position != input.size() || completed != pictures || !output)
                throw std::runtime_error("incomplete AVC diagnostic replay");
#ifdef AVC_DECODE
            if (written != picture_samples) throw std::runtime_error("wrong decoded sample count");
            const char* mode = "decode";
#else
            const char* mode = "encode";
#endif
            std::cout << "SCU200_AVC_PCM_PASS mode=" << mode << " pictures=" << completed
                      << " input_bytes=" << position << " output_bytes=" << written
                      << " stalled_cycles_included=" << cycle - start << '\n';
        }
        dut.final();
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
