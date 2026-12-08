#if defined(HEVC_LOW_DELAY)
#include "Vhevc_low_delay_encoder.h"
using Vhevc_pcm_encoder = Vhevc_low_delay_encoder;
#elif defined(HEVC_INTRA_DC)
#include "Vhevc_intra_dc_encoder.h"
using Vhevc_pcm_encoder = Vhevc_intra_dc_encoder;
#else
#include "Vhevc_pcm_encoder.h"
#endif

#include <cstdint>
#include <fstream>
#include <iostream>
#include <optional>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

#ifndef HEVC_FRAME_CTUS
#define HEVC_FRAME_CTUS (120 * 68)
#endif
constexpr unsigned SamplesPerFrame = HEVC_FRAME_CTUS * 384;

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

void tick(Vhevc_pcm_encoder& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

int main(int argc, const char** argv) try {
#ifdef HEVC_LOW_DELAY
    require(argc == 4, "usage: Vhevc_low_delay_encoder CTU-samples.raw capture.hevc schedule");
    const std::string schedule = argv[3];
    std::vector<uint8_t> reference;
#else
    require(argc == 3, "usage: Vhevc_pcm_encoder CTU-samples.raw result.hevc");
#endif
    std::ifstream source(argv[1], std::ios::binary);
    std::ofstream capture(argv[2], std::ios::binary);
    require(source.good() && capture.good(), "failed to open fixtures");
    std::vector<uint8_t> samples(SamplesPerFrame);
    std::mt19937 random(0xc517);
    Vhevc_pcm_encoder dut;
    dut.start_valid = dut.sample_valid = dut.byte_ready = 0;
#ifdef HEVC_LOW_DELAY
    dut.publish_valid = dut.force_idr = 0;
#endif
    dut.reset = 1;
    tick(dut);
    dut.reset = 0;
    dut.eval();
    unsigned frames = 0;
    while (source.read(reinterpret_cast<char*>(samples.data()), samples.size())) {
        require(dut.start_ready, "previous frame still owned the encoder");
#ifdef HEVC_LOW_DELAY
        char action = schedule.at(frames);
        bool publish = action != 'F';
        dut.force_idr = action == 'I';
        bool predicted = !reference.empty() && !dut.force_idr;
        dut.eval();
        require(dut.reference_required == predicted, "wrong reference selection");
#else
        constexpr bool publish = true;
#endif
        dut.start_valid = 1;
        tick(dut);
        dut.start_valid = 0;
        unsigned offset = 0;
        unsigned bytes = 0;
        uint64_t cycles = 0;
        std::optional<unsigned> held;
        bool offered = false;
        bool done = false;
        while (!done && cycles++ < 4ULL * samples.size()) {
            if (!offered && offset < samples.size() && random() % 7 != 0) offered = true;
            dut.sample_valid = offered;
            dut.sample_data = offered ? samples[offset] : 0;
#ifdef HEVC_LOW_DELAY
            dut.reference_data = offered && predicted ? reference[offset] : dut.sample_data ^ 255;
#endif
            dut.byte_ready = random() % 11 != 0;
            dut.eval();
            unsigned beat = dut.byte_data | (unsigned(dut.byte_last) << 8);
            if (held) require(dut.byte_valid && *held == beat, "encoded byte changed under backpressure");
            if (dut.sample_valid && dut.sample_ready) {
                offered = false;
                ++offset;
            }
            if (dut.byte_valid && dut.byte_ready) {
                if (publish) capture.put(char(dut.byte_data));
                ++bytes;
                done = dut.byte_last;
                held.reset();
            } else if (dut.byte_valid) {
                held = beat;
            }
            tick(dut);
        }
        require(done && offset == samples.size() && capture.good(), "incomplete HEVC frame");
        dut.sample_valid = 0;
#ifdef HEVC_LOW_DELAY
        for (unsigned stall = 0; stall < 13; ++stall) {
            require(dut.publish_ready && !dut.start_ready && !dut.byte_valid,
                    "unfenced result allowed the next descriptor to enter");
            tick(dut);
        }
        dut.publish_success = publish;
        dut.publish_valid = 1;
        tick(dut);
        dut.publish_valid = 0;
        if (publish) reference = samples;
        else reference.clear();
#endif
        std::cout << "frame=" << frames++ << " bytes=" << bytes << " stalled_cycles=" << cycles << '\n';
    }
    require(frames && source.eof() && source.gcount() == 0, "partial or empty HEVC input frame");
#ifdef HEVC_LOW_DELAY
    require(frames == schedule.size(), "different schedule and input lengths");
#endif
    dut.final();
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
