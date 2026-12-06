#pragma once

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <stdexcept>
#include <vector>

// Deterministic, single-ID AXI model. Invoke drive before combinational
// evaluation and sample after evaluation, both before the rising edge.
class Axi256Memory {
public:
    struct Counters {
        unsigned read_beats = 0, write_beats = 0, written_bytes = 0, refills = 0;
        unsigned max_refill = 0, max_write_response_depth = 0, concurrent_bus = 0;
    };

    explicit Axi256Memory(uint64_t start, std::size_t bytes, uint8_t guard = 0)
        : memory(bytes, guard), base(start), read_lo(start), read_hi(start + bytes),
          write_lo(start), write_hi(start + bytes) {}

    std::vector<uint8_t> memory;
    Counters count;
    bool stress = false;

    void allow_read(uint64_t first, uint64_t end) { read_lo = first; read_hi = end; }
    void allow_write(uint64_t first, uint64_t end) { write_lo = first; write_hi = end; }
    bool idle() const { return !read_remaining && !aw_owned && !w_owned && pending_b.empty(); }

    template <typename Dut>
    void drive(Dut& dut, uint64_t cycle) {
        const bool slot = !stress || (cycle % 2 == 0 && (cycle & 1023) >= 96);
        dut.arready = slot && !read_remaining && cycle % 7 != 0;
        if (!r_offered && slot && read_remaining && !r_delay && cycle % 11 != 0) {
            r_offered = true;
            for (unsigned i = 0; i < outgoing.size(); ++i) {
                const auto offset = read_address - base + 4 * i;
                dut.rdata[i] = uint32_t(memory[offset]) | uint32_t(memory[offset+1]) << 8 |
                               uint32_t(memory[offset+2]) << 16 | uint32_t(memory[offset+3]) << 24;
            }
        }
        dut.rvalid = r_offered;
        dut.rlast = read_remaining == 1;
        dut.rresp = 0;
        dut.awready = slot && !aw_owned && pending_b.size() < 8 && cycle % 5 != 0;
        dut.wready = slot && !w_owned && pending_b.size() < 8 && cycle % 7 != 0;
        dut.bvalid = !pending_b.empty() && cycle >= pending_b.front();
        dut.bresp = 0;
    }

    template <typename Dut>
    void sample(Dut& dut, uint64_t cycle) {
        if (r_delay) --r_delay;
        if (read_remaining) ++read_age;
        if (dut.rvalid && dut.rready) {
            ++count.read_beats;
            if (dut.wvalid && dut.wready) ++count.concurrent_bus;
            r_offered = false;
            read_address += 32;
            if (--read_remaining == 0) count.max_refill = std::max(count.max_refill, read_age);
        }
        if (dut.arvalid && dut.arready) {
            const unsigned size = 32u * (dut.arlen + 1);
            validate(dut.araddr, size, read_lo, read_hi);
            ++count.refills;
            read_address = dut.araddr;
            read_remaining = dut.arlen + 1;
            read_age = 0;
            r_delay = stress ? 18 : 4;
        }
        if (dut.awvalid && dut.awready) {
            validate(dut.awaddr, 32, write_lo, write_hi);
            if (dut.awlen != 0)
                throw std::runtime_error("expected a single-beat AXI write");
            write_address = dut.awaddr;
            aw_owned = true;
        }
        if (dut.wvalid && dut.wready) {
            if (!dut.wlast || !dut.wstrb)
                throw std::runtime_error("invalid AXI write beat");
            for (unsigned i = 0; i < outgoing.size(); ++i) outgoing[i] = dut.wdata[i];
            previous_strobe = dut.wstrb;
            w_owned = true;
        }
        if (dut.bvalid && dut.bready) pending_b.pop_front();
        if (aw_owned && w_owned) {
            for (unsigned i = 0; i < 32; ++i) {
                if ((previous_strobe >> i) & 1u) {
                    memory[write_address - base + i] = uint8_t(outgoing[i / 4] >> ((i % 4) * 8));
                    ++count.written_bytes;
                }
            }
            ++count.write_beats;
            aw_owned = w_owned = false;
            pending_b.push_back(cycle + (stress ? 12 : 2));
            count.max_write_response_depth = std::max(count.max_write_response_depth, unsigned(pending_b.size()));
        }
    }

private:
    uint64_t base, read_lo, read_hi, write_lo, write_hi;
    uint64_t read_address = 0, write_address = 0;
    unsigned read_remaining = 0, read_age = 0, r_delay = 0;
    bool aw_owned = false, w_owned = false, r_offered = false;
    std::deque<uint64_t> pending_b;
    uint32_t previous_strobe = 0;
    std::array<uint32_t, 8> outgoing{};

    void validate(uint64_t address, unsigned size, uint64_t first, uint64_t end) const {
        if (address < base || address - base > memory.size() || size > memory.size() - (address - base) ||
            address < first || address > end || size > end - address)
            throw std::runtime_error("AXI transaction crossed outside its owned range");
        if ((address & 31u) || (address & 4095u) + size > 4096)
            throw std::runtime_error("misaligned AXI transaction or 4 KiB boundary crossing");
    }
};
