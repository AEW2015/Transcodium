// SPDX-License-Identifier: 0BSD
#include "Vft601_rx_cdc_tb.h"

#include <cstdint>
#include <iomanip>
#include <iostream>
#include <map>
#include <stdexcept>

namespace {
constexpr unsigned start_ns = 500;

uint32_t data_at(unsigned index) {
    return uint32_t(index) * 0x9e3779b9u + 0xe7a2c143u;
}

unsigned enables_at(unsigned index) {
    return (index % 15) + 1;
}

struct Stats {
    uint64_t first = 0, last = 0;
    std::map<uint64_t, unsigned> gaps;
    unsigned count = 0;

    void observe(uint64_t ns) {
        if (!count++) first = ns;
        else ++gaps[ns - last];
        last = ns;
    }

    void print(const char* name) const {
        std::cout << ' ' << name << "_words=" << count << ' ' << name << "_gaps_ns={";
        bool separator = false;
        for (const auto& [gap, samples] : gaps) {
            if (separator) std::cout << ',';
            separator = true;
            std::cout << gap << ':' << samples;
        }
        std::cout << "} " << name << "_MB_s=" << (count - 1) * 4000.0 / (last - first);
    }
};

void run(unsigned sys_phase, bool stressed) {
    Vft601_rx_cdc_tb dut;
    Stats phy, sink;
    const unsigned words = stressed ? 32768 : 500000;
    const uint64_t deadline_ns = start_ns + uint64_t(words) * 200;
    unsigned warm_words = 0;
    bool held_valid = false;
    uint32_t held_word = 0;
    unsigned held_be = 0;
    dut.ft_clk = dut.sys_clk = 0;
    dut.ft_reset_n = dut.sys_reset_n = 0;
    dut.source_valid = dut.sink_ready = 0;
    dut.eval();
    for (uint64_t ns = 1; ns < deadline_ns && sink.count < words; ++ns) {
        bool inputs_changed = false;
        if (stressed) {
            // Fill the receive path while the sink is stalled, reset both
            // domains, then release their resets at different times.
            if (ns == 100) {
                dut.ft_reset_n = dut.sys_reset_n = 1;
                dut.source_valid = 1;
                dut.source_word = 0xffffffff;
                dut.source_be = 15;
                inputs_changed = true;
            } else if (ns == 410) {
                const unsigned capacity = 16 + FT601_FIFO_REGISTER_TEST;
                if (warm_words == 0 || (FT601_RX_FIFO_TEST && warm_words != capacity))
                    throw std::runtime_error("reset test did not exercise an occupied receive buffer");
                dut.ft_reset_n = dut.sys_reset_n = dut.source_valid = 0;
                inputs_changed = true;
            }
        }
        if (ns == 420) {
            dut.ft_reset_n = 1;
            inputs_changed = true;
        }
        if (ns == 430) {
            dut.sys_reset_n = 1;
            inputs_changed = true;
        }
        if (ns >= start_ns) {
            const bool source_pause = stressed && (ns / 15) % 271 >= 254;
            const bool sink_pause = stressed && (ns / 10) % 223 >= 167;
            const bool source_valid = !source_pause && phy.count < words;
            const uint32_t source_word = data_at(phy.count);
            const unsigned source_be = enables_at(phy.count);
            if (dut.source_valid != source_valid || dut.source_word != source_word ||
                dut.source_be != source_be || dut.sink_ready != !sink_pause) {
                dut.source_valid = source_valid;
                dut.source_word = source_word;
                dut.source_be = source_be;
                dut.sink_ready = !sink_pause;
                inputs_changed = true;
            }
        }
        if (inputs_changed) dut.eval();
        const bool ft_clk = (ns % 15) < 7;
        const bool sys_clk = (ns + sys_phase) % 10 < 5;
        if (ft_clk == dut.ft_clk && sys_clk == dut.sys_clk) continue;
        const bool src_taken = ft_clk && !dut.ft_clk && dut.source_valid && dut.source_ready;
        if (src_taken) {
            if (ns < start_ns) ++warm_words;
            else phy.observe(ns);
        }
        if (sys_clk && !dut.sys_clk) {
            if (ns > 430 && ns < start_ns && dut.sink_valid)
                throw std::runtime_error("receive data survived a coordinated reset");
            if (ns >= start_ns) {
                if (held_valid && (!dut.sink_valid || dut.sink_word != held_word || dut.sink_be != held_be))
                    throw std::runtime_error("sink changed a stalled word");
                held_valid = dut.sink_valid && !dut.sink_ready;
                if (held_valid) {
                    held_word = dut.sink_word;
                    held_be = dut.sink_be;
                }
                if (dut.sink_valid && dut.sink_ready) {
                    if (dut.sink_word != data_at(sink.count) || dut.sink_be != enables_at(sink.count))
                        throw std::runtime_error("received the wrong word or byte enables at index " +
                                                 std::to_string(sink.count));
                    sink.observe(ns);
                }
            }
        }
        dut.ft_clk = ft_clk;
        dut.sys_clk = sys_clk;
        dut.eval();
    }
    if (phy.count != words || sink.count != words)
        throw std::runtime_error("did not transfer every word");
    if (FT601_RX_FIFO_TEST && !stressed && (phy.gaps.size() != 1 || phy.gaps.begin()->first != 15))
        throw std::runtime_error("receive FIFO did not sustain a continuous 66.67 MHz PHY burst");
    std::cout << std::fixed << std::setprecision(6) << "sys_phase_ns=" << sys_phase
              << " profile=" << (FT601_RX_FIFO_TEST ? (FT601_FIFO_REGISTER_TEST ? "fifo-registered" : "fifo") : "mailbox")
              << " stressed=" << stressed << " reset_queued_words=" << warm_words;
    phy.print("phy");
    sink.print("sink");
    std::cout << '\n';
}
}

int main() try {
    for (unsigned phase = 0; phase < 10; ++phase) run(phase, false);
    for (unsigned phase = 0; phase < 10; ++phase) run(phase, true);
    std::cout << "FT601_RX_CDC_PASS\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
