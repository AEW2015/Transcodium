#include "Vav1_camera_stripe_buffer.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <stdexcept>

namespace {
constexpr uint64_t y_base = 0x102800020ull;
constexpr uint64_t uv_base = 0x101000060ull;
constexpr unsigned row_bytes = 1920;

void check(bool okay, const char *failure) {
    if (!okay) throw std::runtime_error(failure);
}

uint32_t source_word(uint64_t address) {
    return uint32_t(address * 0x9e3779b9u) ^ uint32_t(address >> 32);
}

struct Request {
    uint64_t address;
    unsigned due;
    bool malformed, second_beat;
};

struct Tag {
    unsigned slot, bank, lease, stripe;
};

struct Fill {
    Tag tag{};
    unsigned y_lines = 0, total = 0, accepted = 0, terminal = 0, begin_cycle = 0;
    bool malformed = false;
};

struct Word {
    bool uv;
    unsigned row, col, index;
};

class Bench {
    Vav1_camera_stripe_buffer dut;
    std::deque<Request> native;
    Fill fill{};
    unsigned cycle = 0, peak_outstanding = 0, ar_stalls = 0, read_stalls = 0;
    unsigned full_cycles = 0, partial_cycles = 0, reads_while_filling = 0, accepted_words = 0;
    unsigned malformed_native_reads = 0;
    bool held_ar = false;
    uint64_t held_address = 0;

    void evaluate() {
        dut.arready = cycle % 5 != 0;
        dut.rid = 2;
        dut.rresp = 0;
        dut.rlast = 1;
        dut.rvalid = !native.empty() && cycle >= native.front().due;
        if (!native.empty()) {
            dut.rlast = !native.front().malformed || native.front().second_beat;
            for (unsigned word = 0; word < 8; ++word)
                dut.rdata[word] = source_word(native.front().address + 4 * word);
        }
        dut.eval();
    }

    void step() {
        if (held_ar)
            check(dut.arvalid && dut.araddr == held_address && dut.arid == 2 && dut.arlen == 0,
                  "native address changed under backpressure");
        held_ar = dut.arvalid && !dut.arready;
        held_address = dut.araddr;
        ar_stalls += held_ar;
        if (dut.arvalid && dut.arready) {
            check(dut.arid == 2 && dut.arlen == 0 && (dut.araddr & 31) == 0 && fill.accepted < fill.total,
                  "unexpected native line command");
            const uint64_t expected = fill.accepted < fill.y_lines ?
                y_base + fill.tag.stripe * 64ull * row_bytes + 32ull * fill.accepted :
                uv_base + fill.tag.stripe * 32ull * row_bytes + 32ull * (fill.accepted - fill.y_lines);
            check(dut.araddr == expected, "native Y/UV span is out of order or includes padding");
            native.push_back({dut.araddr, cycle + 38 + (fill.accepted * 17) % 5,
                              fill.malformed && fill.accepted == 4, false});
            ++fill.accepted;
        }
        if (dut.rvalid && dut.rready) {
            if (dut.rlast) {
                native.pop_front();
                ++fill.terminal;
            } else {
                native.front().second_beat = true;
                native.front().due = cycle + 3;
            }
        }
        peak_outstanding = std::max(peak_outstanding, static_cast<unsigned>(native.size()));
        check(native.size() <= 16, "issued more than 16 native reads");
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycle;
    }

    void tick() {
        evaluate();
        step();
    }

    template<typename Check> void wait(Check condition) {
        for (unsigned count = 0; count < 100000; ++count) {
            evaluate();
            if (condition()) return;
            step();
        }
        throw std::runtime_error("stripe operation timed out");
    }

    void start_fill(Tag tag, bool malformed = false) {
        check(native.empty(), "overlapped two fill descriptors");
        dut.fill_slot = tag.slot;
        dut.fill_bank = tag.bank;
        dut.fill_lease = tag.lease;
        dut.fill_stripe = tag.stripe;
        dut.fill_y = y_base;
        dut.fill_uv = uv_base;
        dut.fill_valid = 1;
        evaluate();
        check(dut.fill_ready, "fill did not accept an empty destination bank");
        fill = {tag, tag.stripe == 16 ? 3360u : 3840u,
                tag.stripe > 16 ? 0u : tag.stripe == 16 ? 5040u : 5760u, 0, 0, cycle, malformed};
        step();
        dut.fill_valid = 0;
    }

    void finish_fill(unsigned status) {
        wait([&] { return bool(dut.fill_done_valid); });
        const unsigned elapsed = cycle - fill.begin_cycle;
        for (unsigned stall = 0; stall < 4; ++stall) {
            check(dut.fill_done_valid && dut.fill_done_status == status && dut.fill_done_slot == fill.tag.slot &&
                  dut.fill_done_bank == fill.tag.bank && dut.fill_done_lease == fill.tag.lease &&
                  dut.fill_done_stripe == fill.tag.stripe && native.empty() && fill.accepted == fill.terminal,
                  "fill status or ownership changed before all native commands retired");
            tick();
        }
        if (!status) {
            check(fill.accepted == fill.total, "successful fill omitted native lines");
            if (fill.tag.stripe == 16) partial_cycles = elapsed;
            else full_cycles = elapsed;
        } else if (fill.malformed) {
            check(fill.accepted < fill.total && fill.accepted > 5, "malformed read did not stop and drain the fill");
            malformed_native_reads = fill.accepted;
        } else {
            check(fill.accepted == 0, "invalid fill issued a native read");
        }
        dut.fill_done_ready = 1;
        tick();
        dut.fill_done_ready = 0;
    }

    void serve(Tag tag) {
        dut.serve_start_valid = 1;
        dut.serve_start_slot = tag.slot;
        dut.serve_start_bank = tag.bank;
        dut.serve_start_stripe = tag.stripe;
        dut.serve_start_lease = tag.lease + 1;
        evaluate();
        check(!dut.serve_start_ready, "accepted a stale lease");
        step();
        dut.serve_start_lease = tag.lease;
        evaluate();
        check(dut.serve_start_ready, "completed stripe missing from the tagged store");
        step();
        dut.serve_start_valid = 0;
    }

    static uint64_t expected_word(Tag tag, unsigned tile, Word word) {
        const unsigned last = tag.stripe == 16 ? (word.uv ? 27 : 55) : (word.uv ? 31 : 63);
        const unsigned row = tag.stripe * (word.uv ? 32 : 64) + std::min(word.row, last);
        const uint64_t address = (word.uv ? uv_base : y_base) + row * row_bytes +
                                 (tile * 30 + word.col) * 32 + 8 * word.index;
        return uint64_t(source_word(address + 4)) << 32 | source_word(address);
    }

    static Word address(unsigned index) {
        const unsigned line = index / 4;
        const unsigned column = line / 96;
        const unsigned local = line % 96;
        if (local < 64)
            return {false, (local / 2) + (local % 2) * 32, column, index % 4};
        const unsigned uv = local - 64;
        return {true, (uv / 2) + (uv % 2) * 16, column, index % 4};
    }

    void read_words(Tag tag) {
        constexpr unsigned count = 2880 * 4;
        std::array<unsigned, 2> sent{}, received{};
        std::array<bool, 2> held{};
        std::array<uint64_t, 2> data_held{};
        dut.req_valid = 3;
        for (unsigned loop = 0; received[0] != count || received[1] != count; ++loop) {
            check(loop < 50000, "tile lookup timed out");
            for (unsigned tile = 0; tile < 2; ++tile) {
                const unsigned mask = 1 << tile;
                if (sent[tile] == count) dut.req_valid &= ~mask;
                if (loop % 7 != 2 + tile) dut.rsp_ready |= mask;
                else dut.rsp_ready &= ~mask;
                const auto word = address(sent[tile]);
                if (word.uv) dut.req_uv |= mask;
                else dut.req_uv &= ~mask;
                dut.req_row[tile] = word.row;
                dut.req_column[tile] = word.col;
                dut.req_word[tile] = word.index;
            }
            evaluate();
            for (unsigned tile = 0; tile < 2; ++tile) {
                const unsigned mask = 1 << tile;
                if ((dut.req_valid & dut.req_ready) & mask) ++sent[tile];
                if (held[tile])
                    check((dut.rsp_valid & mask) && dut.rsp_data[tile] == data_held[tile],
                          "stripe data changed while stalled");
                held[tile] = (dut.rsp_valid & mask) && !(dut.rsp_ready & mask);
                if (held[tile]) {
                    data_held[tile] = dut.rsp_data[tile];
                    ++read_stalls;
                }
                if ((dut.rsp_valid & dut.rsp_ready) & mask) {
                    check(received[tile] < sent[tile] && !(dut.rsp_error & mask) &&
                          dut.rsp_data[tile] == expected_word(tag, tile, address(received[tile])),
                          "stripe word differs from visible source or padded row");
                    ++received[tile];
                    ++accepted_words;
                    reads_while_filling += !native.empty();
                }
            }
            step();
        }
        dut.req_valid = 0;
        dut.rsp_ready = 0;
    }

    void retire(Tag tag) {
        dut.req_valid = 1;
        dut.req_uv = 0;
        dut.req_row[0] = 0;
        dut.req_column[0] = 31;
        evaluate();
        check(dut.req_ready & 1, "could not place final tile request for fence check");
        step();
        dut.req_valid = 0;
        dut.serve_finish_valid = 1;
        evaluate();
        check(!dut.serve_finish_ready && (dut.rsp_valid & dut.rsp_error & 1) && dut.rsp_data[0] == 0,
              "stripe released before the final word or illegal column did not report an error");
        step();
        dut.rsp_ready = 1;
        tick();
        dut.rsp_ready = 0;
        wait([&] { return bool(dut.serve_finish_ready); });
        step();
        dut.serve_finish_valid = 0;
        dut.fill_bank = tag.bank;
        for (unsigned stall = 0; stall < 4; ++stall) {
            evaluate();
            check(dut.retired_valid && dut.retired_slot == tag.slot && dut.retired_bank == tag.bank &&
                  dut.retired_lease == tag.lease && dut.retired_stripe == tag.stripe && !dut.fill_ready,
                  "bank was reusable before the tagged retirement or the tag changed");
            step();
        }
        dut.retired_ready = 1;
        tick();
        dut.retired_ready = 0;
    }

public:
    void run() {
        dut.clk = 0;
        dut.rst = 1;
        dut.fill_valid = dut.fill_done_ready = dut.serve_start_valid = dut.serve_finish_valid = 0;
        dut.retired_ready = dut.req_valid = dut.rsp_ready = dut.req_uv = 0;
        tick();
        dut.rst = 0;
        const Tag full{0, 0, 123, 0}, partial{0, 1, 123, 16};
        start_fill(full);
        finish_fill(0);
        serve(full);
        start_fill(partial);
        read_words(full);
        retire(full);
        finish_fill(0);
        serve(partial);
        read_words(partial);
        retire(partial);
        start_fill({1, 0, 456, 5}, true);
        finish_fill(2);
        dut.serve_start_slot = 1;
        dut.serve_start_bank = 0;
        dut.serve_start_lease = 456;
        dut.serve_start_stripe = 5;
        evaluate();
        check(!dut.serve_start_ready, "malformed fill published partial stripe data");
        start_fill({1, 0, 789, 17});
        finish_fill(1);
        check(peak_outstanding == 16 && reads_while_filling && ar_stalls && read_stalls,
              "test missed native depth, fill/read overlap, or backpressure");
        std::cout << full_cycles << ' ' << partial_cycles << ' ' << accepted_words << ' ' << reads_while_filling
                  << ' ' << peak_outstanding << ' ' << ar_stalls << ' ' << read_stalls << ' ' << malformed_native_reads
                  << std::endl;
    }
};
}

int main() try {
    Bench().run();
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
