#ifdef PRORES_INPUT
#include "Vprores_transcode_axi.h"
using Dut = Vprores_transcode_axi;
constexpr unsigned surface_writes = 2;
constexpr uint64_t frame_base = 0x84000000;
#else
#include "Vhevc_natural_scale_encode_axi.h"
using Dut = Vhevc_natural_scale_encode_axi;
constexpr unsigned surface_writes = 1;
constexpr uint64_t frame_base = 0;
#endif
#include "axi256_memory.hpp"

#include <fstream>
#include <iostream>
#include <iterator>
#include <sstream>
#include <string>

static std::vector<uint8_t> read_bytes(const char* path) {
    std::ifstream file(path, std::ios::binary);
    if (!file) throw std::runtime_error(std::string("can't open ") + path);
    return {std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>()};
}

static void compare(const std::vector<uint8_t>& expected, size_t& offset, uint32_t data,
                    unsigned bytes, const char* source, uint64_t cycle) {
    for (unsigned lane = 0; lane < bytes; ++lane) {
        const auto byte = uint8_t(data >> (lane * 8));
        if (offset >= expected.size() || byte != expected[offset]) {
            std::ostringstream message;
            message << source << " mismatch at byte " << offset << " cycle " << cycle
                    << " got " << unsigned(byte);
            if (offset < expected.size()) message << " expected " << unsigned(expected[offset]);
            throw std::runtime_error(message.str());
        }
        ++offset;
    }
}

int main(int argc, char** argv) {
    if (argc != 6) {
        std::cerr << "expected two compressed access units, decoded NV12, scaled NV12 and capture path\n";
        return 2;
    }
    try {
        const std::vector<uint8_t> packets[] = {read_bytes(argv[1]), read_bytes(argv[2])};
        const auto decoded = read_bytes(argv[3]);
        const auto scaled = read_bytes(argv[4]);
        std::ofstream output(argv[5], std::ios::binary);
        if (!output || packets[0].empty() || packets[1].empty() ||
            decoded.size() != 2 * 3840 * 2160 * 3 / 2 || scaled.size() != 2 * 1920 * 1080 * 3 / 2)
            throw std::runtime_error("unexpected fixture extent");

        Dut dut;
        Axi256Memory memory(frame_base, 32 * 1024 * 1024);
        memory.stress = true;
        size_t input_packet = 0, input_offset = 0, yuv_offset = 0, scaled_offset = 0;
        unsigned pictures = 0;
        uint64_t first_scaled = 0, last_scaled = 0;
        bool pending_input = false;
        dut.soft_reset = 0;
        for (uint64_t cycle = 0; cycle < 34000000 && pictures < 2; ++cycle) {
            dut.clk = 0;
            dut.reset = cycle < 8;
            const bool has_input = !dut.reset && input_packet < 2;
            dut.in_valid = has_input && (pending_input || cycle % 7 != 2);
            dut.in_data = has_input ? packets[input_packet][input_offset] : 0;
            dut.in_last = has_input && input_offset + 1 == packets[input_packet].size();
            dut.byte_ready = cycle % 13 != 6;
            dut.eval();
            memory.drive(dut, cycle);
            dut.eval();

            if (!dut.reset) {
                if (dut.error) throw std::runtime_error("natural codec reported an error");
                pending_input = dut.in_valid && !dut.in_ready;
                if (dut.in_valid && dut.in_ready && ++input_offset == packets[input_packet].size()) {
                    ++input_packet;
                    input_offset = 0;
                }
                if (dut.decoded_accept) compare(decoded, yuv_offset, dut.decoded_data, 4, "decoded NV12", cycle);
                if (dut.scaled_accept) {
                    compare(scaled, scaled_offset, dut.scaled_data, 2, "scaled NV12", cycle);
                    output.put(char(dut.scaled_data));
                    output.put(char(dut.scaled_data >> 8));
                    if (scaled_offset == scaled.size() / 2) first_scaled = cycle;
                    if (scaled_offset == scaled.size()) last_scaled = cycle;
                }
                if (dut.byte_valid && dut.byte_ready && dut.byte_last) ++pictures;
                memory.sample(dut, cycle);
            }
            dut.clk = 1;
            dut.eval();
        }
        dut.final();
        if (pictures != 2 || input_packet != 2 || yuv_offset != decoded.size() ||
            scaled_offset != scaled.size() ||
            memory.count.written_bytes != decoded.size() / 2 * surface_writes || !memory.idle() || !output)
            throw std::runtime_error("incomplete natural color transport or written byte count");
        std::cout << "SCU200_DECODE_SCALE_PASS decoded=" << yuv_offset << " scaled=" << scaled_offset
                  << " first_scaled_cycle=" << first_scaled << " scaled_gap_cycles=" << last_scaled - first_scaled
                  << " read_requests=" << memory.count.refills
                  << " read_beats=" << memory.count.read_beats
                  << " write_beats=" << memory.count.write_beats << "\n";
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << "\n";
        return 1;
    }
}
