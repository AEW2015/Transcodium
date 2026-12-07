#include "Vshared_stream_bank.h"
#include "packet_vectors.hpp"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <random>
#include <stdexcept>
#include <string_view>

using stream_vectors::Packet;
using stream_vectors::names;
using stream_vectors::packet;

constexpr unsigned maximum_lanes = 4;
constexpr unsigned packets_per_lane = 52;
constexpr unsigned hd_width = 1920, hd_height = 1080, fragment_pixels = 464;
constexpr unsigned packets_per_row = (hd_width + fragment_pixels - 1) / fragment_pixels;
constexpr unsigned packets_per_frame = packets_per_row * hd_height;
constexpr unsigned raw_frames = 4;
constexpr unsigned model_clock = 200000000;

double sc_time_stamp() { return 0; }

static void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

static void tick(Vshared_stream_bank& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static void reset(Vshared_stream_bank& dut) {
    dut.request_valid = 0;
    dut.input_valid = 0;
    dut.out_ready = 0;
    dut.rst = 1;
    tick(dut);
    dut.rst = 0;
    dut.eval();
    require(dut.request_ready == 15 && !dut.out_valid, "arbiter reset failed");
}

static void set_field(uint64_t& value, unsigned width, unsigned lane, unsigned field) {
    const unsigned shift = lane * width;
    const uint64_t mask = ((uint64_t(1) << width) - 1) << shift;
    value = (value & ~mask) | ((uint64_t(field) << shift) & mask);
}

template <class Packed>
static void set_field(Packed& port, unsigned width, unsigned lane, unsigned field) {
    uint64_t value = port;
    set_field(value, width, lane, field);
    port = value;
}

static void descriptor(Vshared_stream_bank& dut, unsigned lane, unsigned mode, const Packet& packet) {
    set_field(dut.mode, 4, lane, mode);
    set_field(dut.size, 16, lane, packet.size);
    set_field(dut.sequence_number, 16, lane, packet.seq);
    set_field(dut.row, 16, lane, packet.row);
    set_field(dut.offset, 16, lane, packet.offset);
    set_field(dut.payload_type, 7, lane, 96);
    set_field(dut.marker, 1, lane, packet.marker);
    set_field(dut.frame_id, 1, lane, packet.fid);
    dut.timestamp[lane] = packet.stamp;
    dut.stream_id[lane] = packet.id;
    dut.extra[lane] = packet.metadata;
}

struct Slot {
    Packet packet;
    unsigned source = 0, sink = 0, index = 0, mode = 0;
    unsigned accepted = 0, started = 0;
    unsigned frame_bytes = 0, frame_request_cycles = 0;
    bool active = false, offered = false, output_done = false;
};

static Packet raw_packet(unsigned lane, unsigned index, unsigned fps) {
    const unsigned frame = index / packets_per_frame;
    const unsigned fragment = index % packets_per_row;
    const unsigned row = (index / packets_per_row) % hd_height;
    const unsigned offset = fragment * fragment_pixels;
    const unsigned end = std::min(hd_width, offset + fragment_pixels);
    const unsigned sequence = 65534 + index;
    Packet p{};
    p.size = (end - offset) * 5 / 2;
    p.seq = sequence & 65535;
    p.stamp = 90000 + frame * (90000 / fps);
    p.id = 0x41a31000 + lane;
    p.metadata = sequence >> 16;
    p.row = row;
    p.offset = offset;
    p.marker = row + 1 == hd_height && end == hd_width;
    p.input.reserve(p.size);
    for (unsigned x = offset; x < end; x += 2) {
        uint64_t pixel_pair = 0;
        for (unsigned component = 0; component < 4; ++component) {
            const unsigned sample = (59 * lane + 17 * frame + 31 * row + 73 * (2 * x + component)) & 1023;
            pixel_pair = (pixel_pair << 10) | sample;
        }
        for (int byte = 4; byte >= 0; --byte) p.input.push_back(pixel_pair >> (8 * byte));
    }
    p.expected = {0x80, uint8_t(96 + 128 * p.marker)};
    stream_vectors::be(p.expected, p.seq, 2);
    stream_vectors::be(p.expected, p.stamp, 4);
    stream_vectors::be(p.expected, p.id, 4);
    stream_vectors::be(p.expected, p.metadata, 2);
    stream_vectors::be(p.expected, p.size, 2);
    stream_vectors::be(p.expected, p.row, 2);
    stream_vectors::be(p.expected, p.offset, 2);
    p.expected.insert(p.expected.end(), p.input.begin(), p.input.end());
    return p;
}

static void replay(Vshared_stream_bank& dut, unsigned streams, bool stalls, unsigned injection_period,
                   unsigned raw_fps = 0) {
    const unsigned packet_count = raw_fps ? raw_frames * packets_per_frame : packets_per_lane;
    reset(dut);
    std::array<Slot, maximum_lanes> slots{};
    std::mt19937 rng(0x42aa86b1);
    unsigned cycles = 0, done = 0, sent_bytes = 0, sink_wait = 0, egress_idle = 0;
    int owner = -1;
    bool held = false;
    unsigned held_byte = 0, held_lane = 0, held_first = 0, held_last = 0;
    while (done != packet_count * streams) {
        ++cycles;
        dut.request_valid = 0;
        dut.input_valid = 0;
        dut.out_ready = raw_fps ? cycles % 13 != 0 : !stalls || rng() % 5 != 0;
        for (unsigned lane = 0; lane < streams; ++lane) {
            auto& slot = slots[lane];
            const unsigned bit = 1u << lane;
            const unsigned release_index = raw_fps ? slot.index / packets_per_frame : slot.index;
            const unsigned offered_cycle = 1 + release_index * injection_period;
            if (!slot.active && slot.index < packet_count && cycles >= offered_cycle && (dut.request_ready & bit)) {
                slot.mode = raw_fps ? 4 : (slot.index + lane * 3) % names.size();
                slot.packet = raw_fps ? raw_packet(lane, slot.index, raw_fps) : packet(slot.mode, lane, slot.index);
                descriptor(dut, lane, slot.mode, slot.packet);
                dut.request_valid |= bit;
            }
            if (slot.active && slot.source < slot.packet.input.size()) {
                slot.offered = slot.offered || raw_fps || !stalls || rng() % 6 != 0;
                if (slot.offered) {
                    dut.input_valid |= bit;
                    set_field(dut.input_data, 8, lane, slot.packet.input[slot.source]);
                }
            }
        }

        dut.eval();
        require(!dut.rejected, "unexpected request rejection");
        if (held) {
            require(dut.out_valid && dut.out_lane == held_lane && dut.out_data == held_byte &&
                    dut.out_first == held_first && dut.out_last == held_last,
                    "shared egress grant or data changed under backpressure");
        }
        held = dut.out_valid && !dut.out_ready;
        held_byte = dut.out_data;
        held_lane = dut.out_lane;
        held_first = dut.out_first;
        held_last = dut.out_last;
        sink_wait += held;
        egress_idle += !dut.out_valid && dut.out_ready;

        for (unsigned lane = 0; lane < streams; ++lane) {
            auto& slot = slots[lane];
            const unsigned bit = 1u << lane;
            if (dut.request_valid & dut.request_ready & bit) {
                require(!slot.active, "shared lane accepted two active descriptors");
                slot.active = true;
                slot.accepted = cycles;
            }
            if (dut.input_valid & dut.input_ready & bit) {
                ++slot.source;
                slot.offered = false;
            }
        }

        if (dut.out_valid && dut.out_ready) {
            const unsigned lane = dut.out_lane;
            require(lane < streams, "egress selected an inactive stream");
            auto& slot = slots[lane];
            require(slot.active && !slot.output_done, "egress selected an inactive packet");
            if (dut.out_first) {
                require(owner == -1 && slot.sink == 0, "first byte interleaved with another packet");
                owner = lane;
                slot.started = cycles;
            }
            require(owner == int(lane), "packet changed owner before last byte");
            require(slot.sink < slot.packet.expected.size() && dut.out_data == slot.packet.expected[slot.sink],
                    "shared egress output differs from the golden bytes");
            ++slot.sink;
            ++sent_bytes;
            require(bool(dut.out_last) == (slot.sink == slot.packet.expected.size()), "incorrect last byte");
            if (dut.out_last) {
                owner = -1;
                slot.output_done = true;
                if (raw_fps) {
                    slot.frame_bytes += slot.sink;
                    slot.frame_request_cycles = std::max(slot.frame_request_cycles, cycles - slot.accepted + 1);
                    if ((slot.index + 1) % packets_per_frame == 0) {
                        const unsigned frame = slot.index / packets_per_frame;
                        std::cout << "raw_frame," << streams << ',' << stalls << ',' << injection_period << ','
                                  << raw_fps << ',' << lane << ',' << frame << ',' << slot.frame_bytes << ','
                                  << cycles << ',' << 1 + frame * injection_period << ','
                                  << slot.frame_request_cycles << '\n';
                        slot.frame_bytes = 0;
                        slot.frame_request_cycles = 0;
                    }
                } else {
                    const unsigned scheduled = 1 + slot.index * injection_period;
                    std::cout << "packet," << streams << ',' << stalls << ',' << injection_period << ','
                              << lane << ',' << slot.index << ',' << slot.mode << ',' << slot.sink << ','
                              << slot.accepted << ',' << slot.started << ',' << cycles << ','
                              << (injection_period ? scheduled : slot.accepted) << '\n';
                }
            }
        }
        for (auto& slot : slots) {
            if (slot.output_done && slot.source == slot.packet.input.size()) {
                slot.active = false;
                slot.output_done = false;
                slot.source = slot.sink = 0;
                ++slot.index;
                ++done;
            }
        }
        tick(dut);
        require(cycles < (raw_fps ? 110000000u : 200000u), "shared egress timed out");
    }
    require(owner == -1 && !dut.out_valid, "shared packet failed to drain");
    std::cout << (raw_fps ? "raw_summary," : "summary,") << streams << ',' << stalls << ',' << injection_period << ','
              << cycles << ',' << done << ',' << sent_bytes << ',' << sink_wait << ',' << egress_idle << '\n';
}

int main(int argc, char** argv) {
    try {
        Vshared_stream_bank dut;
        if (argc == 2 && std::string_view(argv[1]) == "hd") {
            for (unsigned streams : {1u, 2u, 4u})
                for (unsigned fps : {30u, 60u})
                    replay(dut, streams, true, model_clock / fps, fps);
            return 0;
        }
        if (argc != 1) return 2;
        for (unsigned streams : {1u, 2u, 4u}) {
            replay(dut, streams, false, 0);
            replay(dut, streams, true, 0);
            replay(dut, streams, true, 320);
            replay(dut, streams, true, 900);
        }
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
