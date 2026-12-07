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
#if defined(WORD_COUNT_128K_MAILBOX_TEST)
constexpr unsigned input_capacity = 131072;
#elif defined(WORD_COUNT_256K_MAILBOX_TEST)
constexpr unsigned input_capacity = 262140;
#elif defined(NEAR_64K_MAILBOX_TEST)
constexpr unsigned input_capacity = 65532;
#elif defined(LARGE_MAILBOX_TEST)
constexpr unsigned input_capacity = 32768;
#else
constexpr unsigned input_capacity = 8192;
#endif
constexpr unsigned payload_bytes = (reply_words - 4) * 4;
constexpr uint32_t short_window = 1u << 20;
constexpr uint32_t word_mode = 1u << 21;
constexpr uint32_t no_reply = 1u << 22;
#if defined(WORD_COUNT_128K_MAILBOX_TEST) || defined(WORD_COUNT_256K_MAILBOX_TEST)
constexpr bool word_mode_test = true;
#else
constexpr bool word_mode_test = false;
#endif
constexpr uint32_t route = 0x31435648;
constexpr uint32_t command = 0x31524658;
constexpr unsigned end = 1, pending = 2, codec_error = 4, online = 8, rejected = 16;

void append_request(std::vector<uint32_t>& words, const std::vector<uint8_t>& input, uint32_t qualifiers) {
    if (input.size() > 65535 && (!word_mode_test || input.size() % 4))
        throw std::runtime_error("invalid word-count test request");
    const uint32_t length = input.size() > 65535
        ? uint32_t(input.size() / 4) | word_mode
        : uint32_t(input.size());
    words.insert(words.end(), {command, length | qualifiers});
    for (unsigned i = 0; i < input.size(); ++i) {
        if (i % 4 == 0) words.push_back(0);
        words.back() |= uint32_t(input[i]) << (8 * (i % 4));
    }
}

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
    bool hold_input = false;
    bool arm_codec_error = false;
    bool transient_error = false;
#ifdef PICTURE_LIMIT_MAILBOX_TEST
    bool buffer_picture = false;
    bool draining = false;
    size_t read_at = 0;
    std::vector<uint8_t> buffered;
#endif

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
        dut.profile_fault_latched = 0;
        dut.codec_reset_done = 0;
        dut.rx_valid = 0;
        dut.tx_ready = 0;
        dut.s_ready = 0;
        dut.m_valid = 0;
        tick();
        dut.rst = 0;
    }

    Response request(const std::vector<uint8_t>& input, uint32_t qualifiers = 0,
                     std::vector<uint32_t> words = {}) {
        const unsigned window_words = qualifiers & short_window ? 256 : reply_words;
        const unsigned window_payload = (window_words - 4) * 4;
        const bool batched = !words.empty();
        append_request(words, input, qualifiers);
        std::vector<uint32_t> reply;
        unsigned sent = 0;
        bool offered = false, held = false;
        uint32_t held_word = 0;
        bool held_last = false;
        for (unsigned steps = 0; steps < 250000 + 24*words.size() && reply.size() < window_words; ++steps, ++cycle) {
            dut.rx_valid = sent < words.size() && (offered || cycle % 7 != 2);
            dut.rx_data = sent < words.size() ? words[sent] : 0;
            dut.rx_be = 15;
            // Match host sequencing. D3XX starts the read after write completes.
            dut.tx_ready = sent == words.size() && cycle % 11 != 3;
            dut.s_ready = copies == 0 && cycle % 5 != 1;
            dut.m_valid = copies != 0;
            dut.codec_error = transient_error;
            transient_error = false;
            dut.m_last = last_byte && copies == 1;
            dut.m_data = output_byte;
#ifdef PICTURE_LIMIT_MAILBOX_TEST
            if (buffer_picture) {
                dut.s_ready = !draining;
                dut.m_valid = draining;
                dut.m_last = draining && read_at + 1 == buffered.size();
                dut.m_data = draining ? buffered[read_at] : 0;
            }
#endif
            if (hold_input) dut.s_ready = 0;
            dut.eval();
            dut.codec_reset_done = dut.codec_reset;
            dut.trace_seen = 3;
            dut.trace_word = 0xaabbcc00 | dut.trace_index;
            dut.profile_word = 0xaabbdd00 | dut.profile_index;
            dut.eval();
            if (batched && sent < words.size() && (dut.tx_valid || dut.m_ready))
                throw std::runtime_error("silent input turned around the reply interface");
            if (arm_codec_error && dut.s_valid && dut.s_ready) {
                arm_codec_error = false;
                transient_error = true;
            }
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
#ifdef PICTURE_LIMIT_MAILBOX_TEST
            if (buffer_picture) {
                if (dut.codec_reset || (dut.m_valid && dut.m_ready && dut.m_last)) {
                    buffered.clear();
                    draining = false;
                    read_at = 0;
                } else if (dut.s_valid && dut.s_ready) {
                    buffered.insert(buffered.end(), 3, dut.s_data);
                    draining = dut.s_last;
                } else if (dut.m_valid && dut.m_ready) {
                    ++read_at;
                }
            } else
#endif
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
        if (sent != words.size() || reply.size() != window_words || reply[window_words - 4] != route ||
            reply.back() != exchange_id++)
            throw std::runtime_error("invalid reply window");
        const unsigned count = reply[window_words - 2];
        if (count > window_payload) throw std::runtime_error("invalid payload length");
        Response result{reply[window_words - 3], {}};
        for (unsigned i = 0; i < window_payload; ++i) {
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
    if (const auto empty_words = bench.request({}, word_mode);
        empty_words.flags != (online | rejected) || !empty_words.data.empty())
        throw std::runtime_error("zero-word request was accepted");
#ifdef PROFILE_MAILBOX_TEST
    const auto early = bench.request({}, 1u << 19);
    if (early.flags != (online | rejected) || !early.data.empty())
        throw std::runtime_error("profile request accepted before any picture completed");
    bench.dut.profile_fault_latched = 1;
    const auto fault = bench.request({}, 1u << 19);
    if (fault.flags != online || fault.data.size() != 40)
        throw std::runtime_error("latched diagnostic readback requires the codec's live error flag");
    bench.dut.profile_fault_latched = 0;
#endif
#ifdef NEAR_64K_MAILBOX_TEST
    const std::vector<uint8_t> too_long_for_staging(65535, 0xcc);
    const auto oversized = bench.request(too_long_for_staging, short_window | (1u << 16));
    if (oversized.flags != (online | rejected) || !oversized.data.empty())
        throw std::runtime_error("oversized 16-bit descriptor was not drained and rejected");
#endif
#ifdef WORD_COUNT_128K_MAILBOX_TEST
    const auto oversized_words = bench.request(std::vector<uint8_t>(input_capacity + 4, 0xee), short_window);
    if (oversized_words.flags != (online | rejected) || !oversized_words.data.empty())
        throw std::runtime_error("oversized word-count request was not drained and rejected");
#endif
    std::vector<uint8_t> input(word_mode_test ? input_capacity : input_capacity - 1);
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
#ifdef PICTURE_LIMIT_MAILBOX_TEST
    // Exercise a codec that waits for committed input and emits a picture
    // spanning multiple reply windows, with no unread input.
    bench.buffer_picture = true;
    constexpr size_t picture_limit = 2 * input_capacity;
    const unsigned tail_size = word_mode_test ? 4 : 1;
    const std::vector<uint8_t> first_chunk(input_capacity - tail_size, 0x55), second_chunk(input_capacity, 0xaa);
    for (const auto* chunk : {&first_chunk, &second_chunk}) {
        const auto partial = bench.request(*chunk);
        if (partial.flags != online || !partial.data.empty())
            throw std::runtime_error("input-only request did not drain cleanly");
    }
    const auto too_large = bench.request(std::vector<uint8_t>(tail_size + 1, 1), 1u << 16);
    if (too_large.flags != (online | rejected) || !too_large.data.empty())
        throw std::runtime_error("cumulative picture limit was not enforced");
    auto picture = bench.request(std::vector<uint8_t>(tail_size, 0xbb), 1u << 16);
    if (picture.flags != online || picture.data.size() != payload_bytes)
        throw std::runtime_error("full response did not consume the final input byte");
    const auto too_early = bench.request({0xff}, 1u << 16);
    if (too_early.flags != (online | rejected) || !too_early.data.empty())
        throw std::runtime_error("new picture accepted while the prior output was draining");
    while (!(picture.flags & end)) {
        const auto next = bench.request({});
        picture.flags = next.flags;
        picture.data.insert(picture.data.end(), next.data.begin(), next.data.end());
        if (picture.data.size() > picture_limit * 3 || next.data.empty())
            throw std::runtime_error("output-only poll lost picture bytes");
    }
    std::vector<uint8_t> expected = first_chunk;
    expected.insert(expected.end(), second_chunk.begin(), second_chunk.end());
    expected.insert(expected.end(), tail_size, 0xbb);
    if (picture.flags != (online | end) || picture.data != triple(expected))
        throw std::runtime_error("wrong output after polling a multi-window picture");
    const auto after_end = bench.request(short_input, 1u << 16);
    if (after_end.flags != (online | end) || after_end.data != triple(short_input))
        throw std::runtime_error("the next picture did not start with a fresh input budget");
    bench.request(first_chunk);
    bench.request(second_chunk);
    const auto cleared = bench.request({}, 1u << 17);
    const auto after_reset = bench.request(short_input, 1u << 16);
    if (cleared.flags != online || !cleared.data.empty() ||
        after_reset.flags != (online | end) || after_reset.data != triple(short_input))
        throw std::runtime_error("reset did not clear an abandoned picture's input budget");
#ifdef COMPACT_MAILBOX_TEST
    std::vector<uint8_t> compact_input(word_mode_test ? 65536 : 4097);
    for (unsigned i = 0; i < compact_input.size(); ++i) compact_input[i] = uint8_t(i ^ (i >> 8));
    const auto ack = bench.request(compact_input, short_window);
    if (ack.flags != online || !ack.data.empty())
        throw std::runtime_error("compact chunk did not finish before acknowledging");
    auto compact_output = bench.request(short_input, short_window | (1u << 16));
    if (compact_output.flags != online || compact_output.data.size() != 1008)
        throw std::runtime_error("compact output did not fill the first reply");
    compact_input.insert(compact_input.end(), short_input.begin(), short_input.end());
    const auto compact_expected = triple(compact_input);
    while (!(compact_output.flags & end)) {
        const auto next = bench.request({}, short_window);
        compact_output.flags = next.flags;
        compact_output.data.insert(compact_output.data.end(), next.data.begin(), next.data.end());
        if (next.data.empty() || compact_output.data.size() > compact_expected.size())
            throw std::runtime_error("compact output made no progress");
    }
    if (compact_output.flags != (online | end) || compact_output.data != compact_expected)
        throw std::runtime_error("compact output changed staged word order or unaligned bytes");
#endif
#ifdef BATCH_MAILBOX_TEST
    // Two silent chunks and a checked full reply, with an unaligned end.
    std::vector<uint32_t> batch;
    const std::vector<uint8_t> silent{1, 2, 3, 4, 5, 6, 7};
    append_request(batch, silent, no_reply);
    append_request(batch, silent, no_reply);
    const auto combined = bench.request(short_input, 1u << 16, batch);
    auto combined_input = silent;
    combined_input.insert(combined_input.end(), silent.begin(), silent.end());
    combined_input.insert(combined_input.end(), short_input.begin(), short_input.end());
    if (combined.flags != (online | end) || combined.data != triple(combined_input))
        throw std::runtime_error("batched input changed codec byte order or length");

    // A bad middle length is drained, later silent chunks produce no reply,
    // and only the checked final request may return the deferred error.
    batch.clear();
    append_request(batch, silent, no_reply);
    append_request(batch, std::vector<uint8_t>(input_capacity + 4, 0xcc), no_reply);
    append_request(batch, silent, no_reply);
    const auto bad_length = bench.request(short_input, short_window | (1u << 16), batch);
    if (bad_length.flags != (online | rejected) || !bad_length.data.empty())
        throw std::runtime_error("malformed silent chunk did not report a deferred protocol error");
    const auto reset_after_protocol = bench.request({}, 1u << 17);
    if (reset_after_protocol.flags != online || !reset_after_protocol.data.empty())
        throw std::runtime_error("reset after batched protocol error failed");

    // Deassert the fake decoder error before the silent descriptor drains.
    // The checked command must still see the saved one-cycle error.
    batch.clear();
    append_request(batch, std::vector<uint8_t>(1025, 0xaa), no_reply);
    bench.arm_codec_error = true;
    const auto bad_codec = bench.request(short_input, short_window | (1u << 16), batch);
    if (bad_codec.flags != (online | codec_error) || !bad_codec.data.empty())
        throw std::runtime_error("silent chunk lost a transient codec error");
    const auto reset_after_codec = bench.request({}, 1u << 17);
    if (reset_after_codec.flags != online || !reset_after_codec.data.empty())
        throw std::runtime_error("reset after batched codec error failed");

    // An unresponsive codec must not wedge the interface before the final
    // checked command can read the deferred failure and reset the route.
    batch.clear();
    append_request(batch, silent, no_reply);
    bench.hold_input = true;
    const auto stalled = bench.request(short_input, short_window | (1u << 16), batch);
    bench.hold_input = false;
    if (stalled.flags != (online | rejected) || !stalled.data.empty())
        throw std::runtime_error("silent chunk stalled without reporting a deferred protocol error");
    const auto reset_after_stall = bench.request({}, 1u << 17);
    const auto after_stall = bench.request(short_input, 1u << 16);
    if (reset_after_stall.flags != online || !reset_after_stall.data.empty() ||
        after_stall.flags != (online | end) || after_stall.data != triple(short_input))
        throw std::runtime_error("checked input did not recover after a silent chunk stalled");
#endif
#endif
    std::cout << "AVANT_STREAM_MAILBOX_PASS\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
