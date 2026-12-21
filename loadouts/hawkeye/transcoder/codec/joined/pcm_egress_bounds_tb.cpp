#include "Vprores_pcm_egress_writer.h"

#include <algorithm>
#include <cstdint>
#include <iostream>
#include <stdexcept>

namespace {
constexpr unsigned Capacity = 0x4c0000;
constexpr uint64_t Base = 0x102b40000;

void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

uint8_t sample(unsigned offset) {
    return static_cast<uint8_t>((offset >> 5) ^ offset);
}

void tick(Vprores_pcm_egress_writer& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void drive(Vprores_pcm_egress_writer& dut, unsigned bytes, unsigned status) {
    const unsigned physical_bytes = std::min(bytes, Capacity);
    unsigned accepted = 0;
    unsigned addresses = 0;
    unsigned data_beats = 0;
    unsigned replies = 0;
    dut.output_base = Base;
    dut.start_valid = 1;
    tick(dut);
    dut.start_valid = 0;
    for (unsigned cycle = 0; !dut.done_valid && cycle < Capacity * 2; ++cycle) {
        dut.awready = cycle % 7 != 1;
        dut.wready = cycle % 11 != 5;
        dut.bvalid = replies < std::min(addresses, data_beats);
        dut.bid = 3;
        dut.bresp = 0;
        dut.byte_valid = accepted < bytes;
        dut.byte_last = dut.byte_valid && accepted + 1 == bytes;
        dut.byte_data = sample(accepted);
        dut.source_done = accepted == bytes;
        dut.eval();
        if (dut.awvalid && dut.awready) {
            require(dut.awaddr == Base + 32u * addresses && dut.awaddr < Base + physical_bytes,
                    "PCM write address escaped the acquired aperture");
            ++addresses;
        }
        if (dut.wvalid && dut.wready) {
            const unsigned offset = 32 * data_beats++;
            require(offset < physical_bytes, "extra PCM write payload beat");
            for (unsigned lane = 0; lane < 32; ++lane) {
                const bool active = offset + lane < physical_bytes;
                require(bool((dut.wstrb >> lane) & 1) == active, "incorrect PCM tail byte enable");
                if (active) {
                    const auto actual = static_cast<uint8_t>(dut.wdata[lane / 4] >> (8 * (lane % 4)));
                    require(actual == sample(offset + lane), "PCM payload was reordered");
                }
            }
        }
        if (dut.bvalid && dut.bready) ++replies;
        if (dut.byte_valid && dut.byte_ready) ++accepted;
        tick(dut);
    }
    const unsigned expected_beats = (physical_bytes + 31) / 32;
    require(accepted == bytes && addresses == expected_beats && data_beats == expected_beats &&
            replies == expected_beats, "source or write fence debt remains");
    require(dut.done_valid && dut.done_status == status && dut.done_bytes == (status ? 0 : bytes),
            "PCM writer reported the wrong size or overflow status");
    dut.done_ready = 1;
    tick(dut);
    dut.done_ready = 0;
    require(dut.start_ready, "PCM capacity test left a busy writer");
}
}

int main() try {
    Vprores_pcm_egress_writer dut;
    dut.clk = dut.start_valid = dut.cancel = dut.done_ready = 0;
    dut.byte_valid = dut.byte_last = dut.source_done = dut.source_status = 0;
    dut.awready = dut.wready = dut.bvalid = dut.bresp = 0;
    dut.rst = 1;
    tick(dut);
    dut.rst = 0;
    dut.eval();
    drive(dut, Capacity - 1, 0);
    drive(dut, Capacity, 0);
    drive(dut, Capacity + 1, 0xe4);
    std::cout << "PCM_EGRESS_BOUNDS_PASS partial_tail_bytes=31 exact_capacity=" << Capacity
              << " overflow_bytes_exposed=0 all_write_responses_drained=1\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
