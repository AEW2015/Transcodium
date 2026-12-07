// SPDX-License-Identifier: 0BSD
#include "Vavant_stream_mailbox.h"

#include <algorithm>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {
constexpr unsigned reply_words = 4096;
#ifdef SUPERSPEED_MAILBOX_TEST
constexpr unsigned packet_words = 256;
#else
constexpr unsigned packet_words = 128;
#endif
#ifdef LARGE_MAILBOX_TEST
constexpr unsigned input_capacity = 32768;
#else
constexpr unsigned input_capacity = 8192;
#endif
constexpr unsigned payload_bytes = (reply_words - 4) * 4;
constexpr uint32_t route = 0x31435648;
constexpr uint32_t command = 0x31524658;
constexpr unsigned end = 1, pending = 2, online = 8, rejected = 16;

struct Response {
    unsigned flags;
    std::vector<uint8_t> data;
};

struct Bench {
    Vavant_stream_mailbox dut;
    unsigned exchange_id = 0;
    unsigned cycle = 0;
    unsigned copies = 0;
    uint8_t output_byte = 0;
    bool last_byte = false;

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

    Bench() {
        dut.clk = 0;
        dut.rst = 1;
        dut.codec_online = 1;
        dut.codec_error = 0;
        dut.codec_reset_done = 0;
        dut.rx_valid = 0;
        dut.tx_ready = 0;
        dut.s_ready = 0;
        dut.m_valid = 0;
        tick();
        dut.rst = 0;
    }

    Response request(const std::vector<uint8_t>& input, uint32_t qualifiers = 0) {
        std::vector<uint32_t> words{command, uint32_t(input.size()) | qualifiers};
        for (unsigned i = 0; i < input.size(); ++i) {
            if (i % 4 == 0) words.push_back(0);
            words.back() |= uint32_t(input[i]) << (8 * (i % 4));
        }
        std::vector<uint32_t> reply;
        unsigned sent = 0;
        bool offered = false, held = false;
        uint32_t held_word = 0;
        bool held_last = false;
        for (unsigned steps = 0; steps < 250000 && reply.size() < reply_words; ++steps, ++cycle) {
            dut.rx_valid = sent < words.size() && (offered || cycle % 7 != 2);
            dut.rx_data = sent < words.size() ? words[sent] : 0;
            dut.rx_be = 15;
            // Match host sequencing. D3XX starts the read after write completes.
            dut.tx_ready = sent == words.size() && cycle % 11 != 3;
            dut.s_ready = copies == 0 && cycle % 5 != 1;
            dut.m_valid = copies != 0;
            dut.m_last = last_byte && copies == 1;
            dut.m_data = output_byte;
            dut.eval();
            dut.codec_reset_done = dut.codec_reset;
            dut.trace_seen = 3;
            dut.trace_word = 0xaabbcc00 | dut.trace_index;
            dut.profile_word = 0xaabbdd00 | dut.profile_index;
            dut.eval();
            if (held && (!dut.tx_valid || dut.tx_data != held_word || bool(dut.tx_last) != held_last))
                throw std::runtime_error("reply changed while stalled");
            held = dut.tx_valid && !dut.tx_ready;
            held_word = dut.tx_data;
            held_last = dut.tx_last;
            offered = dut.rx_valid && !dut.rx_ready;
            if (dut.rx_valid && dut.rx_ready) ++sent;
            if (dut.tx_valid && dut.tx_ready) {
                reply.push_back(dut.tx_data);
                if (bool(dut.tx_last) != (reply.size() % packet_words == 0))
                    throw std::runtime_error("incorrect reply packet boundary");
            }
            if (dut.codec_reset) copies = 0;
            else if (dut.s_valid && dut.s_ready) {
                copies = 3;
                output_byte = dut.s_data;
                last_byte = dut.s_last;
            } else if (dut.m_valid && dut.m_ready) {
                --copies;
            }
            tick();
        }
        if (sent != words.size() || reply.size() != reply_words || reply[reply_words - 4] != route ||
            reply.back() != exchange_id++)
            throw std::runtime_error("invalid reply window");
        const unsigned count = reply[reply_words - 2];
        if (count > payload_bytes) throw std::runtime_error("invalid payload length");
        Response result{reply[reply_words - 3], {}};
        for (unsigned i = 0; i < payload_bytes; ++i) {
            const uint8_t byte = reply[i / 4] >> (8 * (i % 4));
            if (i < count) result.data.push_back(byte);
            else if (byte) throw std::runtime_error("nonzero reply padding");
        }
        return result;
    }
};

std::vector<uint8_t> triple(const std::vector<uint8_t>& input) {
    std::vector<uint8_t> output;
    for (uint8_t byte : input) output.insert(output.end(), 3, byte);
    return output;
}
}

int main() try {
    Bench bench;
    if (const auto reset = bench.request({}, 1u << 17); reset.flags != online || !reset.data.empty())
        throw std::runtime_error("reset exchange failed");
#ifdef PROFILE_MAILBOX_TEST
    const auto early = bench.request({}, 1u << 19);
    if (early.flags != (online | rejected) || !early.data.empty())
        throw std::runtime_error("profile request accepted before any picture completed");
#endif
    std::vector<uint8_t> input(input_capacity - 1);
    for (unsigned i = 0; i < input.size(); ++i) input[i] = uint8_t(i * 17 + i / 13);
    auto first = bench.request(input, 1u << 16);
    if (first.flags != (online | pending) || first.data.size() != payload_bytes)
        throw std::runtime_error("full reply did not retain unread input");
    if (auto conflict = bench.request({0xff}); conflict.flags != (online | pending | rejected) ||
                                               !conflict.data.empty())
        throw std::runtime_error("pending request was overwritten");
    auto flags = first.flags;
    while (!(flags & end)) {
        const auto next = bench.request({});
        flags = next.flags;
        first.data.insert(first.data.end(), next.data.begin(), next.data.end());
        if (first.data.size() > input.size() * 3 || next.data.empty())
            throw std::runtime_error("incomplete or oversized poll reply");
    }
    if (flags != (online | end) || first.data != triple(input))
        throw std::runtime_error("poll did not finish the exact stream");

    const std::vector<uint8_t> short_input{1, 2, 3, 4, 5};
    auto short_reply = bench.request(short_input, 1u << 16);
    if (short_reply.flags != (online | end) || short_reply.data != triple(short_input))
        throw std::runtime_error("unaligned input or output failed");
#ifdef TRACE_MAILBOX_TEST
    const auto trace = bench.request({}, 1u << 18);
    if (trace.flags != online || trace.data.size() != 260 ||
        trace.data[0] != 3 || trace.data[1] || trace.data[2] || trace.data[3])
        throw std::runtime_error("invalid trace header");
    for (unsigned index = 0; index < 64; ++index) {
        const auto offset = 4 + index * 4;
        if (trace.data[offset] != index || trace.data[offset+1] != 0xcc ||
            trace.data[offset+2] != 0xbb || trace.data[offset+3] != 0xaa)
            throw std::runtime_error("incorrect trace word");
    }
#endif
#ifdef PROFILE_MAILBOX_TEST
    const auto conflict = bench.request({}, (1u << 18) | (1u << 19));
    if (conflict.flags != (online | rejected) || !conflict.data.empty())
        throw std::runtime_error("overlapping trace and profile qualifiers were accepted");
    const auto profile = bench.request({}, 1u << 19);
    if (profile.flags != online || profile.data.size() != 40)
        throw std::runtime_error("invalid profile reply");
    for (unsigned index = 0; index < 10; ++index) {
        const auto offset = index * 4;
        if (profile.data[offset] != index || profile.data[offset+1] != 0xdd ||
            profile.data[offset+2] != 0xbb || profile.data[offset+3] != 0xaa)
            throw std::runtime_error("incorrect profile word");
    }
    const auto after_profile = bench.request(short_input, 1u << 16);
    if (after_profile.flags != (online | end) || after_profile.data != triple(short_input))
        throw std::runtime_error("profile request interfered with codec traffic");
#else
    const auto profile = bench.request({}, 1u << 19);
    if (profile.flags != (online | rejected) || !profile.data.empty())
        throw std::runtime_error("disabled profile request was accepted");
#endif
    std::cout << "AVANT_STREAM_MAILBOX_PASS\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
