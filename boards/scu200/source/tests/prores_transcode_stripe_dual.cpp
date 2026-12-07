#include "Vprores_transcode_stripe_dual.h"
#include "verilated.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using Cycle = std::uint64_t;
constexpr Cycle clock_hz = 200000000;
constexpr Cycle rate = 60;

struct Stream {
    std::vector<std::vector<std::uint8_t>> packets;
    std::ofstream output;
    std::size_t submitted = 0;
    std::size_t offset = 0;
    std::size_t completed = 0;
    bool update_beat = true;
    Cycle first_steady_completion = 0;
    Cycle last_completion = 0;
    Cycle max_latency = 0;
    Cycle max_gap = 0;

    Stream(const char* output_path, const char* playlist_path)
        : output(output_path, std::ios::binary) {
        if (!output) throw std::runtime_error("cannot open AV1 output");
        std::ifstream playlist(playlist_path);
        if (!playlist) throw std::runtime_error("cannot open ProRes playlist");
        for (std::string path; std::getline(playlist, path);) {
            std::ifstream packet(path, std::ios::binary);
            if (!packet) throw std::runtime_error("cannot open " + path);
            packets.emplace_back(std::istreambuf_iterator<char>(packet),
                                 std::istreambuf_iterator<char>());
            if (packets.back().empty()) throw std::runtime_error("empty ProRes packet");
        }
        if (packets.size() < 3) throw std::runtime_error("need at least three pictures per stream");
    }

    static Cycle release(std::size_t frame, unsigned port) {
        return 1 + (frame * clock_hz + rate - 1) / rate + port * (clock_hz / rate / 3);
    }

    void drive(Vprores_transcode_stripe_dual& dut, Cycle cycle, unsigned port) {
        const unsigned bit = 1U << port;
        if (submitted == packets.size() || cycle < release(submitted, port)) return;
        const auto& packet = packets[submitted];
        const std::size_t length = std::min<std::size_t>(32, packet.size() - offset);
        if (update_beat) {
            for (unsigned word = 0; word < 8; ++word) dut.in_data[port * 9 + word] = 0;
            for (unsigned byte = 0; byte < length; ++byte) {
                dut.in_data[port * 9 + byte / 4] |=
                    std::uint32_t{packet[offset + byte]} << (8 * (byte % 4));
            }
            dut.in_data[port * 9 + 8] = 0xffffffffU >> (32 - length);
            update_beat = false;
        }
        dut.in_valid |= bit;
        if (offset + length == packet.size()) dut.in_last |= bit;
    }

    void sample(const Vprores_transcode_stripe_dual& dut, Cycle cycle, unsigned port) {
        const unsigned bit = 1U << port;
        if (dut.stream_error & bit) throw std::runtime_error("codec rejected a valid picture");
        if (dut.in_valid & dut.in_ready & bit) {
            offset += 32;
            if (dut.in_last & bit) {
                ++submitted;
                offset = 0;
            }
            update_beat = true;
        }
        if (!(dut.byte_valid & dut.byte_ready & bit)) return;
        if (completed >= submitted) throw std::runtime_error("output preceded end of input");
        output.put(static_cast<char>((dut.byte_data >> (8 * port)) & 0xff));
        if (!(dut.byte_last & bit)) return;
        const Cycle latency = cycle - release(completed, port) + 1;
        max_latency = std::max(max_latency, latency);
        if (last_completion) max_gap = std::max(max_gap, cycle - last_completion);
        if (completed == 1) first_steady_completion = cycle;
        last_completion = cycle;
        std::cout << "PRORES_DUAL_PICTURE port=" << port << " frame=" << completed
                  << " cycle=" << cycle << " latency_cycles=" << latency
                  << " keyframe=" << ((dut.keyframe >> port) & 1) << '\n';
        ++completed;
    }

    void check(unsigned port) {
        output.close();
        // Check the deadline for every picture. Measure drift after the
        // initial keyframe, which takes a different path through the encoder.
        const Cycle first_latency = first_steady_completion - release(1, port) + 1;
        const Cycle last_latency = last_completion - release(completed - 1, port) + 1;
        if (!output || max_latency * rate > 2 * clock_hz ||
            last_latency > first_latency + clock_hz / 1000)
            throw std::runtime_error("60 fps deadline or backlog gate failed");
        const double fps = double((completed - 2) * clock_hz) /
                           double(last_completion - first_steady_completion);
        std::cout << "PRORES_DUAL_STREAM_PASS port=" << port << " frames=" << completed
                  << " fps=" << fps << " max_latency_cycles=" << max_latency
                  << " max_gap_cycles=" << max_gap << '\n';
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    if (argc != 5) {
        std::cerr << "usage: " << argv[0] << " out0.obu playlist0.txt out1.obu playlist1.txt\n";
        return 2;
    }
    try {
        std::array<Stream, 2> streams{Stream(argv[1], argv[2]), Stream(argv[3], argv[4])};
        Vprores_transcode_stripe_dual dut;
        dut.reset = 3;
        dut.in_valid = 0;
        dut.in_last = 0;
        dut.byte_ready = 0;
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
        dut.reset = 0;

        Cycle deadline = 0;
        for (unsigned port = 0; port < streams.size(); ++port) {
            deadline = std::max(deadline, Stream::release(streams[port].packets.size() + 1, port));
        }
        std::array<std::uint32_t, 2> random{0x11fcc327, 0xb7e15162};
        for (Cycle cycle = 1; cycle <= deadline; ++cycle) {
            dut.clk = 0;
            dut.in_valid = 0;
            dut.in_last = 0;
            dut.byte_ready = 0;
            for (unsigned port = 0; port < streams.size(); ++port) {
                streams[port].drive(dut, cycle, port);
                random[port] = (random[port] >> 1) ^ ((0U - (random[port] & 1U)) & 0xd0000001U);
                if (random[port] & 31U) dut.byte_ready |= 1U << port;
            }
            dut.eval();
            for (unsigned port = 0; port < streams.size(); ++port) streams[port].sample(dut, cycle, port);
            dut.clk = 1;
            dut.eval();
            if (streams[0].completed == streams[0].packets.size() &&
                streams[1].completed == streams[1].packets.size()) {
                for (unsigned port = 0; port < streams.size(); ++port) streams[port].check(port);
                return 0;
            }
        }
        throw std::runtime_error("dual-stream simulation timed out");
    } catch (const std::exception& ex) {
        std::cerr << ex.what() << '\n';
        return 1;
    }
}
