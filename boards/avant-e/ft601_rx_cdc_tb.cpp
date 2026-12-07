// SPDX-License-Identifier: 0BSD
#include "Vft601_rx_cdc_tb.h"

#include <cstdint>
#include <iomanip>
#include <iostream>
#include <map>
#include <stdexcept>

namespace {
constexpr unsigned words = 500000;
constexpr unsigned start_ns = 100;
constexpr uint64_t deadline_ns = uint64_t(words) * 200;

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

void run(unsigned sys_phase) {
    Vft601_rx_cdc_tb dut;
    Stats phy, sink;
    dut.ft_clk = dut.sys_clk = dut.reset_n = 0;
    dut.source_valid = 0;
    dut.eval();
    for (uint64_t ns = 1; ns < deadline_ns && sink.count < words; ++ns) {
        if (ns == start_ns) {
            dut.reset_n = 1;
            dut.source_valid = 1;
            dut.source_word = data_at(0);
            dut.source_be = enables_at(0);
            dut.eval();
        }
        const bool ft_clk = (ns % 15) < 7;
        const bool sys_clk = (ns + sys_phase) % 10 < 5;
        const bool src_taken = ft_clk && !dut.ft_clk && dut.source_valid && dut.source_ready;
        if (src_taken) phy.observe(ns);
        if (sys_clk && !dut.sys_clk && dut.sink_valid) {
            if (dut.sink_word != data_at(sink.count) || dut.sink_be != enables_at(sink.count))
                throw std::runtime_error("received the wrong word or byte enables at index " +
                                         std::to_string(sink.count));
            sink.observe(ns);
        }
        dut.ft_clk = ft_clk;
        dut.sys_clk = sys_clk;
        dut.eval();
        if (src_taken) {
            dut.source_valid = phy.count < words;
            dut.source_word = data_at(phy.count);
            dut.source_be = enables_at(phy.count);
            dut.eval();
        }
    }
    if (phy.count != words || sink.count != words)
        throw std::runtime_error("did not transfer every word");
    std::cout << std::fixed << std::setprecision(6) << "sys_phase_ns=" << sys_phase;
    phy.print("phy");
    sink.print("sink");
    std::cout << '\n';
}
}

int main() try {
    for (unsigned phase = 0; phase < 10; ++phase) run(phase);
    std::cout << "FT601_RX_CDC_PASS\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
