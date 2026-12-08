#ifdef AVC_LOW_DELAY
#include "Vavc_low_delay1080.h"
using Vavc_intra_pcm1080 = Vavc_low_delay1080;
#else
#include "Vavc_intra_pcm1080.h"
#endif

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <random>
#include <sstream>
#include <stdexcept>
#include <vector>

namespace {
#ifndef AVC_PCM_WIDTH
#define AVC_PCM_WIDTH 1920
#define AVC_PCM_HEIGHT 1080
#endif
constexpr unsigned Width = AVC_PCM_WIDTH;
constexpr unsigned Height = AVC_PCM_HEIGHT;
constexpr unsigned MbColumns = Width / 16;
constexpr unsigned MbRows = (Height + 15) / 16;
constexpr unsigned Luma = Width * Height;
constexpr unsigned NativeBytes = Luma * 3 / 2;
constexpr unsigned CodedBytes = MbColumns * MbRows * 384;

void require(bool correct, const char* message) {
    if (!correct) throw std::runtime_error(message);
}

void tick(Vavc_intra_pcm1080& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void reset(Vavc_intra_pcm1080& dut) {
    dut.reset = 1;
    dut.clk = 0;
    dut.start_valid = 0;
    dut.pixel_valid = 0;
    dut.byte_ready = 0;
#ifdef AVC_LOW_DELAY
    dut.force_idr = 0;
    dut.publish_valid = 0;
#endif
    dut.eval();
    tick(dut);
    dut.reset = 0;
    dut.eval();
    require(dut.start_ready && !dut.byte_valid, "reset did not return to idle");
}

std::vector<std::uint8_t> macroblocks(const std::vector<std::uint8_t>& frame) {
    std::vector<std::uint8_t> pcm;
    pcm.reserve(CodedBytes);
    for (unsigned my = 0; my < MbRows; ++my) {
        for (unsigned mx = 0; mx < MbColumns; ++mx) {
            for (unsigned plane = 0; plane < 3; ++plane) {
                const unsigned side = plane ? 8 : 16;
                const unsigned stride = plane ? Width / 2 : Width;
                const unsigned lines = plane ? Height / 2 : Height;
                const unsigned offset = plane ? Luma + (plane - 1) * Luma / 4 : 0;
                for (unsigned y = 0; y < side; ++y) {
                    const unsigned first = offset + stride * std::min(my * side + y, lines - 1) + mx * side;
                    pcm.insert(pcm.end(), frame.begin() + first, frame.begin() + first + side);
                }
            }
        }
    }
    return pcm;
}

void start(Vavc_intra_pcm1080& dut) {
    require(dut.start_ready && !dut.byte_valid, "previous picture failed to retire");
    dut.start_valid = 1;
    tick(dut);
    dut.start_valid = 0;
}

void replay(Vavc_intra_pcm1080& dut, std::ostream& stream, const std::vector<std::uint8_t>& pcm, unsigned sequence
#ifdef AVC_LOW_DELAY
            , const std::vector<std::uint8_t>& reference, char action
#endif
) {
#ifdef AVC_LOW_DELAY
    dut.force_idr = action == 'I';
    dut.eval();
    bool needs_reference = !reference.empty() && !dut.force_idr;
    require(dut.reference_required == needs_reference, "wrong preceding reference ownership");
#endif
    start(dut);
    std::mt19937 random(1660 + sequence);
    bool offering = false, holding = false;
    std::uint8_t held_value = 0;
    bool held_last = false;
    unsigned sent = 0, received = 0;
    for (std::uint64_t cycle = 0; cycle < 4 * pcm.size(); ++cycle) {
        offering |= sent < pcm.size() && (!sequence || random() % 6 != 0);
        dut.pixel_valid = offering;
        if (offering) {
            dut.pixel_data = pcm.at(sent);
#ifdef AVC_LOW_DELAY
            dut.reference_data = needs_reference ? reference.at(sent) : (pcm.at(sent) ^ 255);
#endif
        }
        dut.byte_ready = !sequence || random() % 5 != 0;
        dut.eval();
        if (holding) require(dut.byte_valid && held_value == dut.byte_data && held_last == dut.byte_last,
                             "output beat changed under stall");
        holding = dut.byte_valid && !dut.byte_ready;
        held_value = dut.byte_data;
        held_last = dut.byte_last;
        if (dut.pixel_valid && dut.pixel_ready) {
            ++sent;
            offering = false;
        }
        const bool done = dut.byte_valid && dut.byte_ready && dut.byte_last;
        if (dut.byte_valid && dut.byte_ready) {
            stream.put(static_cast<char>(dut.byte_data));
            ++received;
        }
        tick(dut);
        if (done) {
            require(sent == CodedBytes && stream.good(), "partial picture reached output");
            std::cout << sequence << '\t' << received << '\t' << cycle + 1 << '\n';
#ifdef AVC_LOW_DELAY
            for (unsigned wait = 0; wait < 17; ++wait) {
                require(dut.publish_ready && !dut.start_ready && !dut.byte_valid,
                        "a picture started or emitted twice before the write fence");
                tick(dut);
            }
            dut.publish_valid = 1;
            dut.publish_success = action != 'F';
            tick(dut);
            dut.publish_valid = 0;
#endif
            return;
        }
    }
    throw std::runtime_error("encoder did not retire the input picture");
}
}

int main(int argc, char** argv) try {
#ifdef AVC_LOW_DELAY
    require(argc == 4, "usage: Vavc_low_delay1080 input.i420 output.h264 schedule");
    const std::string schedule = argv[3];
    std::vector<std::uint8_t> reference;
#else
    require(argc == 3, "usage: Vavc_intra_pcm1080 input.i420 output.h264");
#endif
    std::ifstream frames(argv[1], std::ios::binary);
    std::ofstream capture(argv[2], std::ios::binary);
    require(frames.good() && capture.good(), "could not open input or output fixture");
    Vavc_intra_pcm1080 dut;
    reset(dut);
    start(dut);
    dut.byte_ready = 1;
    for (unsigned cycle = 0; cycle < 90; ++cycle) tick(dut);
    dut.pixel_valid = 1;
    dut.pixel_data = 0;
    tick(dut);
    reset(dut);

    std::vector<std::uint8_t> picture(NativeBytes);
    unsigned sequence = 0;
    while (frames.read(reinterpret_cast<char*>(picture.data()), picture.size()) || frames.gcount()) {
        require(frames.gcount() == NativeBytes, "truncated I420 picture");
#ifdef AVC_LOW_DELAY
        char action = schedule.at(sequence);
        if (action == 'R') {
            reset(dut);
            reference.clear();
        }
        auto current = macroblocks(picture);
        std::ostringstream pending;
        replay(dut, pending, current, sequence++, reference, action);
        if (action == 'F') reference.clear();
        else {
            capture << pending.str();
            reference = std::move(current);
        }
#else
        replay(dut, capture, macroblocks(picture), sequence++);
#endif
    }
    require(sequence > 0, "empty test fixture");
#ifdef AVC_LOW_DELAY
    require(sequence == schedule.size() && capture.good(), "different schedule and input lengths");
#endif
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
