#include "Vshared_stream_bank.h"
#include "packet_vectors.hpp"

#include <array>
#include <cstdint>
#include <iostream>
#include <random>
#include <stdexcept>

using stream_vectors::Packet;
using stream_vectors::names;
using stream_vectors::packet;

constexpr unsigned maximum_lanes = 4;
constexpr unsigned packets_per_lane = 52;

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
    bool active = false, offered = false, output_done = false;
};

static void replay(Vshared_stream_bank& dut, unsigned streams, bool stalls, unsigned injection_period) {
    reset(dut);
    std::array<Slot, maximum_lanes> slots{};
    std::mt19937 rng(0x42aa86b1);
    unsigned cycles = 0, done = 0, sent_bytes = 0, sink_wait = 0, egress_idle = 0;
    int owner = -1;
    bool held = false;
    unsigned held_byte = 0, held_lane = 0, held_first = 0, held_last = 0;
    while (done != packets_per_lane * streams) {
        ++cycles;
        dut.request_valid = 0;
        dut.input_valid = 0;
        dut.out_ready = !stalls || rng() % 5 != 0;
        for (unsigned lane = 0; lane < streams; ++lane) {
            auto& slot = slots[lane];
            const unsigned bit = 1u << lane;
            const unsigned offered_cycle = 1 + slot.index * injection_period;
            if (!slot.active && slot.index < packets_per_lane && cycles >= offered_cycle) {
                slot.mode = (slot.index + lane * 3) % names.size();
                slot.packet = packet(slot.mode, lane, slot.index);
                descriptor(dut, lane, slot.mode, slot.packet);
                dut.request_valid |= bit;
            }
            if (slot.active && slot.source < slot.packet.input.size()) {
                slot.offered = slot.offered || !stalls || rng() % 6 != 0;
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
                const unsigned scheduled = 1 + slot.index * injection_period;
                std::cout << "packet," << streams << ',' << stalls << ',' << injection_period << ','
                          << lane << ',' << slot.index << ',' << slot.mode << ',' << slot.sink << ','
                          << slot.accepted << ',' << slot.started << ',' << cycles << ','
                          << (injection_period ? scheduled : slot.accepted) << '\n';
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
        require(cycles < 200000, "shared egress timed out");
    }
    require(owner == -1 && !dut.out_valid, "shared packet failed to drain");
    std::cout << "summary," << streams << ',' << stalls << ',' << injection_period << ','
              << cycles << ',' << done << ',' << sent_bytes << ',' << sink_wait << ',' << egress_idle << '\n';
}

int main() {
    try {
        Vshared_stream_bank dut;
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
