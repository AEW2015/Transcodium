#ifdef AVC_LOW_DELAY
#include "Vavc_low_delay_decode1080.h"
using Vavc_intra_pcm_decode1080 = Vavc_low_delay_decode1080;
#else
#include "Vavc_intra_pcm_decode1080.h"
#endif

#include <algorithm>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <random>
#include <stdexcept>
#include <string>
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

void tick(Vavc_intra_pcm_decode1080& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

std::vector<std::uint8_t> visible(const std::vector<std::uint8_t>& pcm) {
    require(pcm.size() == CodedBytes, "successful output did not cover exactly one coded picture");
    std::vector<std::uint8_t> frame(NativeBytes);
    auto next = pcm.begin();
    for (unsigned my = 0; my < MbRows; ++my) {
        for (unsigned mx = 0; mx < MbColumns; ++mx) {
            for (unsigned plane = 0; plane < 3; ++plane) {
                const unsigned side = plane ? 8 : 16;
                const unsigned stride = plane ? Width / 2 : Width;
                const unsigned lines = plane ? Height / 2 : Height;
                const unsigned offset = plane ? Luma + (plane - 1) * Luma / 4 : 0;
                for (unsigned y = 0; y < side; ++y, next += side) {
                    if (my * side + y >= lines) continue;
                    const unsigned first = offset + stride * (my * side + y) + mx * side;
                    std::copy_n(next, side, frame.begin() + first);
                }
            }
        }
    }
    return frame;
}

void replay(Vavc_intra_pcm_decode1080& dut, const std::vector<std::uint8_t>& input,
            unsigned want_status, bool want_provisional, unsigned sequence,
            std::vector<std::uint8_t>& published, std::ostream& capture
#ifdef AVC_LOW_DELAY
            , bool predicted, bool publish_success, std::vector<std::uint8_t>& reference
#endif
) {
    require(!input.empty() && dut.start_ready, "empty access unit or previous descriptor still live");
    const auto before = published;
#ifdef AVC_LOW_DELAY
    dut.predicted = predicted;
    unsigned reference_reads = 0;
    bool presenting_reference = false;
#endif
    dut.start_valid = 1;
    tick(dut);
    dut.start_valid = 0;
    std::mt19937 random(1620 + sequence);
    std::vector<std::uint8_t> provisional;
    bool offering = false, holding = false;
    std::uint8_t held = 0;
    unsigned sent = 0, terminal_wait = 0;
    for (std::uint64_t cycle = 0; cycle < 4 * input.size() + 2 * CodedBytes + 100; ++cycle) {
        offering |= sent < input.size() && random() % 6 != 0;
        dut.byte_valid = offering;
        if (offering) {
            dut.byte_data = input.at(sent);
            dut.byte_last = sent + 1 == input.size();
        }
        dut.pixel_ready = random() % 5 != 0;
        dut.done_ready = terminal_wait == 7;
#ifdef AVC_LOW_DELAY
        presenting_reference |= !reference.empty() && random() % 7 != 0;
        dut.reference_valid = presenting_reference;
        if (presenting_reference && provisional.size() < reference.size()) {
            dut.reference_data = reference[provisional.size()];
        }
#endif
        dut.eval();
        if (holding) require(dut.pixel_valid && held == dut.pixel_data, "provisional pixel changed under stall");
        holding = dut.pixel_valid && !dut.pixel_ready;
        held = dut.pixel_data;
        if (dut.pixel_valid && dut.pixel_ready) {
#ifdef AVC_LOW_DELAY
            require(dut.pixel_index == provisional.size(), "out-of-order pixel address");
#endif
            provisional.push_back(dut.pixel_data);
        }
#ifdef AVC_LOW_DELAY
        if (dut.reference_ready && dut.reference_valid) {
            ++reference_reads;
            presenting_reference = false;
        }
#endif
        if (dut.byte_valid && dut.byte_ready) {
            ++sent;
            offering = false;
        }
        if (dut.done_valid) {
            if (dut.done_status != want_status || dut.start_ready || sent != input.size()) {
                std::cerr << "job " << sequence << " reported " << unsigned(dut.done_status) << " expected "
                          << want_status << " at " << sent << " of " << input.size() << " bytes\n";
            }
            require(dut.done_status == want_status && !dut.start_ready && sent == input.size(),
                    "status was wrong or retired ahead of the access-unit boundary");
            ++terminal_wait;
        }
        const bool retired = dut.done_valid && dut.done_ready;
        tick(dut);
        if (!retired) continue;
        require(want_provisional == !provisional.empty(), "unexpected provisional surface activity");
#ifdef AVC_LOW_DELAY
        if (!want_status) {
            for (unsigned wait = 0; wait < 17; ++wait) {
                require(dut.publish_ready && !dut.start_ready && !dut.byte_ready && !dut.pixel_valid,
                        "a descriptor became available before the write fence");
                tick(dut);
            }
            dut.publish_valid = 1;
            dut.publish_success = publish_success;
            tick(dut);
            dut.publish_valid = 0;
        }
        bool committed = want_status == 0 && publish_success;
        if (committed) reference = provisional;
        else if (want_status == 0) reference.clear();
#else
        bool committed = want_status == 0;
#endif
        if (committed) {
            published = visible(provisional);
            capture.write(reinterpret_cast<const char*>(published.data()), published.size());
        } else {
            require(published == before, "rejected job changed the last committed surface");
        }
        std::cout << sequence << '\t' << want_status << '\t' << sent << '\t' << provisional.size() << '\t' << cycle + 1;
#ifdef AVC_LOW_DELAY
        std::cout << '\t' << reference_reads << '\t' << committed;
#endif
        std::cout << '\n';
        return;
    }
    throw std::runtime_error("decoder did not retire the access unit");
}
}

int main(int argc, char** argv) try {
    require(argc == 3, "usage: Vavc_intra_pcm_decode1080 jobs.txt capture.i420");
    std::ifstream jobs(argv[1]);
    std::ofstream capture(argv[2], std::ios::binary);
    require(jobs.good() && capture.good(), "could not open jobs or output fixture");
    Vavc_intra_pcm_decode1080 dut;
    dut.reset = 1;
    dut.clk = 0;
    dut.start_valid = dut.byte_valid = dut.done_ready = 0;
#ifdef AVC_LOW_DELAY
    dut.publish_valid = dut.reference_valid = 0;
    std::vector<std::uint8_t> reference;
    unsigned predicted, publish_success;
#endif
    dut.eval();
    tick(dut);
    dut.reset = 0;
    dut.eval();
    std::vector<std::uint8_t> published;
    std::string name;
    unsigned status, provisional, sequence = 0;
    while (jobs >> name >> status >> provisional) {
        std::ifstream packet(name, std::ios::binary);
        require(packet.good(), "could not read job access unit");
        const std::vector<std::uint8_t> input{std::istreambuf_iterator<char>(packet), {}};
#ifdef AVC_LOW_DELAY
        require(bool(jobs >> predicted >> publish_success), "missing IDR/P classification or publication outcome");
        replay(dut, input, status, provisional, sequence++, published, capture, predicted, publish_success, reference);
#else
        replay(dut, input, status, provisional, sequence++, published, capture);
#endif
    }
    require(jobs.eof() && sequence > 0 && capture.good(), "invalid job list or capture failure");
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
