#include "Vavc_rtp_packetizer.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>

static void require(bool condition, const char* error) {
    if (!condition) throw std::runtime_error(error);
}

static void tick(Vavc_rtp_packetizer& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static uint32_t read_field(std::istream& file) {
    uint32_t value = 0;
    for (unsigned i = 0; i < 32; i += 8) {
        const int byte = file.get();
        require(byte >= 0, "truncated NAL descriptor");
        value |= uint32_t(byte) << i;
    }
    return value;
}

static void write_packet(std::ofstream& file, const std::vector<uint8_t>& packet) {
    for (unsigned i = 0; i < 32; i += 8) file.put(static_cast<char>(packet.size() >> i));
    file.write(reinterpret_cast<const char*>(packet.data()), packet.size());
    require(file.good(), "could not write packetizer fixture");
}

static void check_rejection(Vavc_rtp_packetizer& dut) {
    dut.nal_valid = 1;
    dut.nal_bytes = 0;
    tick(dut);
    require(dut.nal_error && dut.nal_ready && !dut.output_valid, "accepted empty NAL descriptor");
    dut.nal_bytes = 1;
    tick(dut);
    dut.nal_valid = 0;
    dut.input_data = 0xfc;
    dut.input_valid = 1;
    tick(dut);
    require(dut.nal_error && dut.nal_ready && !dut.output_valid, "accepted forbidden AVC header");
    dut.input_valid = 0;
}

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    try {
        Vavc_rtp_packetizer dut;
        dut.rst = 1;
        tick(dut);
        dut.rst = 0;
        check_rejection(dut);
        std::ifstream input(argv[1], std::ios::binary);
        std::ofstream output(argv[2], std::ios::binary);
        require(input.good() && output.good(), "could not open RTP fixture");
        uint64_t cycles = 0, bytes = 0, packets = 0, max_nal_cycles = 0;
        unsigned units = 0;
        while (input.peek() != EOF) {
            const unsigned extent = read_field(input);
            dut.nal_bytes = extent;
            dut.timestamp = read_field(input);
            dut.ssrc = read_field(input);
            const unsigned first_sequence = read_field(input);
            const unsigned flags = read_field(input);
            dut.initial_sequence = first_sequence;
            dut.end_of_access_unit = (flags >> 8) & 1;
            dut.payload_type = flags & 127;
            std::vector<uint8_t> nal(extent);
            input.read(reinterpret_cast<char*>(nal.data()), nal.size());
            require(size_t(input.gcount()) == nal.size(), "truncated NAL body");
            dut.nal_valid = 1;
            dut.eval();
            require(dut.nal_ready, "NAL descriptor slot did not retire");
            tick(dut);
            dut.nal_valid = 0;
            const uint64_t started = cycles++;
            const uint64_t packet_start = packets;
            size_t accepted = 0;
            bool held = false, offered = false;
            unsigned held_data = 0, held_first = 0, held_last = 0;
            std::vector<uint8_t> packet;
            while (!dut.nal_ready) {
                offered = accepted < nal.size() && (offered || cycles % 17 > 2);
                dut.input_valid = offered;
                dut.input_data = offered ? nal[accepted] : 0;
                dut.output_ready = cycles % 11 > 1;
                dut.eval();
                require(!dut.nal_error, "packetizer rejected a valid AVC NAL");
                if (held)
                    require(dut.output_valid && dut.output_data == held_data && dut.output_first == held_first &&
                            dut.output_last == held_last, "RTP output changed under stalls");
                held = dut.output_valid && !dut.output_ready;
                held_data = dut.output_data;
                held_first = dut.output_first;
                held_last = dut.output_last;
                if (dut.input_valid && dut.input_ready) {
                    ++accepted;
                    offered = false;
                }
                if (dut.output_valid && dut.output_ready) {
                    require(bool(dut.output_first) == packet.empty(), "incorrect RTP first flag");
                    packet.push_back(dut.output_data);
                    ++bytes;
                    if (dut.output_last) {
                        write_packet(output, packet);
                        packet.clear();
                        ++packets;
                    }
                }
                tick(dut);
                require(++cycles - started < 250 + 9 * uint64_t(extent), "RTP packetizer stalled");
            }
            require(accepted == nal.size() && packet.empty() && packets > packet_start,
                    "RTP packetization omitted bytes or a packet boundary");
            require(dut.next_sequence == ((first_sequence + packets - packet_start) & 65535),
                    "next RTP sequence is inconsistent");
            const uint64_t elapsed = cycles - started;
            if (elapsed > max_nal_cycles) max_nal_cycles = elapsed;
            ++units;
        }
        require(units != 0, "empty RTP fixture");
        std::cout << units << ' ' << packets << ' ' << bytes << ' ' << cycles << ' ' << max_nal_cycles << '\n';
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
