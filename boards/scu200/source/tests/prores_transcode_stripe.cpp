#ifdef DDR_CONTROL
#include "Vprores_transcode_axi.h"
#include "codec-coverage/axi256_memory.hpp"
using Dut = Vprores_transcode_axi;
#elif defined(STRIPE_WIDE_INPUT)
#include "Vprores_transcode_stripe_wide.h"
using Dut = Vprores_transcode_stripe_wide;
#else
#include "Vprores_transcode_stripe.h"
using Dut = Vprores_transcode_stripe;
#endif
#include "verilated.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <vector>

namespace {
std::vector<std::uint8_t> read_packet(const char* path) {
    std::ifstream file(path, std::ios::binary);
    if (!file) throw std::runtime_error("cannot open ProRes packet");
    std::vector<std::uint8_t> packet{std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>()};
    if (packet.empty()) throw std::runtime_error("empty ProRes packet");
    return packet;
}

void tick(Dut& dut) {
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
}

void drive_input(Dut& dut, const std::vector<std::uint8_t>& packet, std::size_t offset) {
    dut.in_valid = offset < packet.size();
    dut.in_last = offset + 1 == packet.size();
    dut.in_data = dut.in_valid ? packet[offset] : 0;
#ifdef STRIPE_WIDE_INPUT
    dut.in_pair = offset + 1 < packet.size();
    dut.in_second_last = offset + 2 == packet.size();
    dut.in_second = dut.in_pair ? packet[offset + 1] : 0;
#endif
}

std::size_t accepted_bytes(const Dut& dut) {
#ifdef STRIPE_WIDE_INPUT
    return dut.pair_ready ? 2 : 1;
#else
    static_cast<void>(dut);
    return 1;
#endif
}

#ifndef DDR_CONTROL
void test_truncation(Dut& dut, std::vector<std::uint8_t> packet) {
    packet.resize(packet.size() / 4);
    if (packet.empty()) throw std::runtime_error("input too short for truncation test");
    std::size_t consumed = 0;
    for (unsigned cycle = 1; cycle <= 20000000; ++cycle) {
        dut.clk = 0;
        drive_input(dut, packet, consumed);
        dut.byte_ready = 1;
        dut.eval();
        if (dut.byte_valid || dut.error) throw std::runtime_error("truncated picture produced output");
        if (dut.in_valid && dut.in_ready) consumed += accepted_bytes(dut);
        if (dut.frame_rejected) {
            if (consumed != packet.size()) throw std::runtime_error("leftover compressed input");
            std::cout << "PRORES_STRIPE_REJECT_PASS cycles=" << cycle << '\n';
            dut.clk = 1;
            dut.eval();
            return;
        }
        dut.clk = 1;
        dut.eval();
    }
    throw std::runtime_error("truncated packet did not retire");
}
#endif

void run_sequence(Dut& dut, const std::vector<std::vector<std::uint8_t>>& packets,
                  std::ofstream& output) {
    std::size_t source = 0, offset = 0, completed = 0, emitted = 0;
    std::vector<std::uint64_t> starts(packets.size());
    std::uint64_t previous_completion = 0;
    std::uint32_t random = 0x11fcc327;
#ifdef DDR_CONTROL
    Axi256Memory memory(0x84000000, 32 * 1024 * 1024);
    memory.stress = true;
#endif
    for (std::uint64_t cycle = 1; cycle <= 20000000ULL * packets.size(); ++cycle) {
        dut.clk = 0;
        if (source < packets.size()) drive_input(dut, packets[source], offset);
        else dut.in_valid = 0;
        random = (random >> 1) ^ ((0U - (random & 1U)) & 0xd0000001U);
        dut.byte_ready = (random & 31U) != 0;
        dut.eval();
#ifdef DDR_CONTROL
        memory.drive(dut, cycle);
        dut.eval();
#else
        if (dut.frame_rejected) throw std::runtime_error("valid packet was rejected");
#endif
        if (dut.error) throw std::runtime_error("encoder error");
        if (dut.in_valid && dut.in_ready) {
            if (offset == 0) starts[source] = cycle;
            offset += accepted_bytes(dut);
            if (offset == packets[source].size()) {
                ++source;
                offset = 0;
            }
        }
        if (dut.byte_valid && dut.byte_ready) {
            output.put(static_cast<char>(dut.byte_data));
            ++emitted;
            if (dut.byte_last) {
                if (completed >= source) throw std::runtime_error("output preceded end of packet");
                std::cout << "PRORES_STRIPE_PICTURE frame=" << completed
                          << " latency_cycles=" << cycle - starts[completed] + 1
                          << " gap_cycles=" << (previous_completion ? cycle - previous_completion : 0)
                          << " bytes=" << emitted << " keyframe=" << unsigned(dut.keyframe) << '\n';
                previous_completion = cycle;
                emitted = 0;
                ++completed;
            }
        }
#ifdef DDR_CONTROL
        memory.sample(dut, cycle);
#endif
        dut.clk = 1;
        dut.eval();
        if (completed == packets.size()) {
#ifdef DDR_CONTROL
            if (!memory.idle()) throw std::runtime_error("undrained frame AXI traffic");
            std::cout << "PRORES_DDR_SURFACE reads=" << memory.count.read_beats
                      << " writes=" << memory.count.write_beats
                      << " written_bytes=" << memory.count.written_bytes << '\n';
#endif
            return;
        }
    }
    throw std::runtime_error("streaming ProRes simulation timed out");
}
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    if (argc < 3) {
        std::cerr << "usage: Vprores_transcode_stripe output.obu packet.icpf [packet.icpf ...]\n";
        return 2;
    }
    try {
        std::ofstream output(argv[1], std::ios::binary);
        if (!output) throw std::runtime_error("cannot open AV1 output");
        std::vector<std::vector<std::uint8_t>> packets;
        for (int index = 2; index < argc; ++index) packets.push_back(read_packet(argv[index]));
        Dut dut;
#ifdef DDR_CONTROL
        dut.soft_reset = 0;
#endif
        dut.reset = 1;
        dut.in_valid = 0;
        dut.byte_ready = 0;
        for (unsigned cycle = 0; cycle < 4; ++cycle) tick(dut);
        dut.reset = 0;
#ifndef DDR_CONTROL
        test_truncation(dut, packets.front());
#endif
        run_sequence(dut, packets, output);
        if (!output) throw std::runtime_error("could not save output");
        std::cout << "PRORES_STRIPE_PASS frames=" << argc - 2 << '\n';
        return 0;
    } catch (const std::exception& ex) {
        std::cerr << ex.what() << '\n';
        return 1;
    }
}
