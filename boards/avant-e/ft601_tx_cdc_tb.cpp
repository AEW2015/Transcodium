// SPDX-License-Identifier: 0BSD
#include "Vft601_tx_cdc_tb.h"

#include <cstdint>
#include <iomanip>
#include <iostream>
#include <stdexcept>

namespace {
constexpr unsigned packet_words = 256;
constexpr unsigned footer_words = 4;
constexpr unsigned start_ns = 52500;

unsigned logical_payload(unsigned packet) {
    return packet % 5 == 4 ? 101 : (packet_words - footer_words) * 4;
}

uint32_t test_word(unsigned index) {
    const unsigned packet = index / packet_words;
    const unsigned offset = index % packet_words;
    const unsigned payload = logical_payload(packet);
    switch (offset) {
        case 252: return 0x31315641; // AV11
        case 253: return payload == 101 ? 9 : 8;
        case 254: return payload;
        case 255: return packet;
        default: {
            const unsigned byte_at = offset * 4;
            if (byte_at >= payload) return 0;
            const auto value = uint32_t(index) * 0x9e3779b9u + 0x31415927u;
            return byte_at + 4 <= payload ? value : value & ((1u << (8 * (payload - byte_at))) - 1u);
        }
    }
}

void run(unsigned phase, bool stressed) {
    Vft601_tx_cdc_tb dut;
    const unsigned words = packet_words * (stressed ? 30 : 64);
    const uint64_t deadline_ns = start_ns + uint64_t(words) * 230;
    unsigned warm_words = 0, sent = 0, received = 0, blocked = 0;
    uint64_t first = 0, previous = 0;
    bool offered = false, held = false;
    uint32_t held_word = 0;
    dut.ft_clk = dut.sys_clk = 0;
    dut.ft_reset_n = dut.sys_reset_n = 0;
    dut.source_valid = dut.source_last = dut.sink_ready = 0;
    dut.source_word = 0;
    dut.eval();

    for (uint64_t ns = 1; ns < deadline_ns && received < words; ++ns) {
        if (stressed && ns == 100) dut.ft_reset_n = dut.sys_reset_n = 1;
        if (stressed && ns > 100 && ns < 51000) {
            // The host is stalled while at least one complete old packet
            // is queued. Those words must not survive the coordinated reset.
            dut.source_valid = 1;
            dut.source_word = 0xdeadbeefu;
            dut.source_last = warm_words % packet_words == packet_words - 1;
        }
        if (ns == 51000) {
            const unsigned fifo_capacity = 1024 + 16 + FT601_FIFO_REGISTER_TEST;
            if (stressed && (warm_words <= packet_words ||
                             (FT601_TX_FIFO_TEST && warm_words != fifo_capacity)))
                throw std::runtime_error("reset test never queued a complete transmit packet");
            dut.ft_reset_n = dut.sys_reset_n = dut.source_valid = 0;
        }
        if (ns == 52000) {
            dut.ft_reset_n = 1;
            dut.sink_ready = 1;
        }
        if (ns == 52030) dut.sys_reset_n = 1;
        if (ns >= start_ns) {
            const bool pause_source = stressed && (ns / 10) % 179 >= 166;
            const bool pause_sink = stressed && (ns / 15) % 103 >= 78;
            dut.source_valid = sent < words && (offered || !pause_source);
            dut.source_word = test_word(sent);
            dut.source_last = sent % packet_words == packet_words - 1;
            dut.sink_ready = !pause_sink;
        }
        dut.eval();
        const bool ft_clk = (ns % 15) < 7;
        const bool sys_clk = (ns + phase) % 10 < 5;
        if (sys_clk && !dut.sys_clk) {
            if (ns < start_ns && dut.source_valid && dut.source_ready) ++warm_words;
            if (ns >= start_ns) {
                offered = dut.source_valid && !dut.source_ready;
                blocked += offered;
                if (dut.source_valid && dut.source_ready) ++sent;
            }
        }
        if (ft_clk && !dut.ft_clk) {
            if (ns >= 52000 && ns < start_ns && dut.sink_valid)
                throw std::runtime_error("queued transmit data survived reset");
            if (ns >= start_ns) {
                if (held && (!dut.sink_valid || dut.sink_word != held_word || dut.sink_be != 15))
                    throw std::runtime_error("active FT601 write changed while TXE was stalled");
                held = dut.sink_valid && !dut.sink_ready;
                if (held) held_word = dut.sink_word;
                if (dut.sink_valid && dut.sink_ready) {
                    if (dut.sink_word != test_word(received) || dut.sink_be != 15)
                        throw std::runtime_error("TX word, byte enables or footer differs");
                    if (!received) first = ns;
                    else if (received % packet_words == 0 && ns - previous < 60)
                        throw std::runtime_error("missing FT601 turnaround at the 1024-byte boundary");
                    else if (!stressed && received % packet_words != 0 && ns - previous != 15)
                        throw std::runtime_error("PHY stalled inside an always-ready packet");
                    previous = ns;
                    ++received;
                }
            }
        }
        dut.ft_clk = ft_clk;
        dut.sys_clk = sys_clk;
        dut.eval();
    }
    if (sent != words || received != words || (FT601_TX_FIFO_TEST && stressed && !blocked))
        throw std::runtime_error("transmit test did not transfer all words or exercise backpressure");
    std::cout << std::fixed << std::setprecision(6) << "sys_phase_ns=" << phase
              << " profile=" << (FT601_TX_FIFO_TEST ? (FT601_FIFO_REGISTER_TEST ? "fifo-registered" : "fifo") : "mailbox")
              << " stressed=" << stressed << " packets=" << received / packet_words
              << " reset_queued_words=" << warm_words
              << " backpressure_clocks=" << blocked
              << " phy_MB_s=" << (received - 1) * 4000.0 / (previous - first) << '\n';
}
}

int main() try {
    for (unsigned phase = 0; phase < 10; ++phase) run(phase, false);
    for (unsigned phase = 0; phase < 10; ++phase) run(phase, true);
    std::cout << "FT601_TX_CDC_PASS\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
