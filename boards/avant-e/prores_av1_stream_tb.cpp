// SPDX-License-Identifier: 0BSD
#include "Vavant_prores_stream.h"

#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {
constexpr bool slow_link = AV11_SLOW_LINK != 0;
constexpr size_t default_chunk_bytes = 32768;
constexpr size_t full_reply_words = 4096;
constexpr size_t compact_reply_words = 256;
constexpr uint32_t compact = 1u << 20;
constexpr uint32_t command = 0x31524658; // XFR1
constexpr uint32_t route = 0x31315641; // AV11
constexpr unsigned end = 1, pending = 2, codec_error = 4, online = 8;
constexpr uint32_t last = 1u << 16, reset = 1u << 17;
constexpr uint32_t word_count = 1u << 21;
constexpr uint32_t no_reply = 1u << 22;

void append_request(std::vector<uint32_t>& words, const std::vector<uint8_t>& bytes, uint32_t qualifiers) {
    if (bytes.size() > 65535 && bytes.size() % 4)
        throw std::runtime_error("AV11 word-count request is unaligned");
    const uint32_t encoded_length = bytes.size() > 65535
        ? uint32_t(bytes.size() / 4) | word_count
        : uint32_t(bytes.size());
    words.insert(words.end(), {command, encoded_length | qualifiers});
    for (size_t i = 0; i < bytes.size(); ++i) {
        if (i % 4 == 0) words.push_back(0);
        words.back() |= uint32_t(bytes[i]) << (8 * (i % 4));
    }
}

size_t request_chunk_bytes() {
    if (const char* configured = std::getenv("AVANT_AV11_CHUNK")) {
#ifdef AV11_COMPACT_TEST
        constexpr size_t maximum = 262140;
#else
        constexpr size_t maximum = default_chunk_bytes;
#endif
        size_t parsed = 0;
        const std::string value(configured);
        const auto chunk = std::stoul(value, &parsed);
        if (parsed != value.size() || chunk == 0 || chunk > maximum)
            throw std::runtime_error("AV11 request chunk size out of range");
        return chunk;
    }
    return default_chunk_bytes;
}

#if defined(AV1_DIAG_TEST) || defined(AV11_COMPACT_TEST)
constexpr uint32_t profile = 1u << 19;

uint32_t reported_word(const std::vector<uint8_t>& data, size_t index) {
    const size_t offset = index * 4;
    return uint32_t(data.at(offset)) | uint32_t(data.at(offset + 1)) << 8 |
           uint32_t(data.at(offset + 2)) << 16 | uint32_t(data.at(offset + 3)) << 24;
}
#endif

#ifdef AV1_DIAG_TEST
uint32_t crc32(const std::vector<uint8_t>& data) {
    uint32_t crc = ~uint32_t{0};
    for (uint8_t byte : data) {
        crc ^= byte;
        for (unsigned bit = 0; bit < 8; ++bit)
            crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
    }
    return ~crc;
}

std::pair<size_t, size_t> first_slice_payload(const std::vector<uint8_t>& input) {
    const size_t picture = 8 + (size_t(input.at(8)) << 8) + input.at(9);
    const size_t table = picture + 8;
    const size_t slice_mb = size_t{1} << ((input.at(picture + 7) >> 4) & 3);
    const size_t start = table + 2 * (240 / slice_mb) * 135;
    const size_t payload = start + (input.at(start) >> 3);
    const size_t end = start + (size_t(input.at(table)) << 8) + input.at(table + 1);
    if (payload >= end || end > input.size())
        throw std::runtime_error("invalid AV11 first-slice test fixture");
    return {payload, end};
}
#endif

struct Reply {
    unsigned flags;
    std::vector<uint8_t> payload;
};

struct Bench {
    const size_t chunk_bytes = request_chunk_bytes();
    Vavant_prores_stream dut;
    const bool fast_rx_link = std::getenv("AVANT_AV11_FAST_LINK") != nullptr;
    const bool fast_tx_link = std::getenv("AVANT_AV11_FAST_TX") != nullptr;
    const bool full_output_drain = std::getenv("AVANT_AV11_FULL_OUTPUT_DRAIN") != nullptr;
    const bool batch_input = std::getenv("AVANT_AV11_BATCH_INPUT") != nullptr;
    uint64_t cycles = 0;
    uint32_t sequence = 0;

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    Bench() {
        dut.clk = 0;
        dut.rst = 1;
        dut.rx_valid = 0;
        dut.tx_ready = 0;
        dut.eval();
        tick();
        dut.rst = 0;
    }

    Reply request(const std::vector<uint8_t>& bytes, uint32_t qualifiers = 0,
                  std::vector<uint32_t> words = {}) {
        const size_t reply_words = qualifiers & compact ? compact_reply_words : full_reply_words;
        const size_t payload_bytes = (reply_words - 4) * 4;
        if (slow_link || fast_rx_link) {
            // Model the host gap even when ingress can hold a USB burst.
            dut.rx_valid = 0;
            dut.tx_ready = 0;
            for (unsigned idle = 0; idle < 3000; ++idle) tick();
        }
        const bool batched = !words.empty();
        append_request(words, bytes, qualifiers);
        std::vector<uint32_t> reply;
        size_t sent = 0;
        bool offered = false;
        const uint64_t deadline = cycles +
            (batched ? 20000000 : bytes.size() > default_chunk_bytes ? 6000000 : 2000000);
        while (cycles < deadline && reply.size() < reply_words) {
            const bool rx_slot = fast_rx_link ? cycles % 3 != 2 :
                                 slow_link ? cycles % 11 == 2 : cycles % 7 != 2;
            const bool tx_slot = fast_tx_link ? cycles % 3 != 2 :
                                 slow_link || fast_rx_link ? cycles % 11 == 3 : cycles % 11 != 3;
            dut.rx_valid = sent < words.size() && (offered || rx_slot);
            dut.rx_data = sent < words.size() ? words[sent] : 0;
            dut.rx_be = 15;
            // The host starts the reply read after writing the entire request.
            dut.tx_ready = sent == words.size() && tx_slot;
            dut.eval();
            if (batched && sent < words.size() && dut.tx_valid)
                throw std::runtime_error("silent AV11 request produced a premature reply");
            offered = dut.rx_valid && !dut.rx_ready;
            if (dut.rx_valid && dut.rx_ready) ++sent;
            if (dut.tx_valid && dut.tx_ready) {
                reply.push_back(dut.tx_data);
                if (bool(dut.tx_last) != (reply.size() % USB_PACKET_WORDS == 0))
                    throw std::runtime_error("incorrect USB packet boundary");
            }
            tick();
        }
        if (sent != words.size() || reply.size() != reply_words)
            throw std::runtime_error("AV11 exchange " + std::to_string(sequence) +
                                     " timed out after " + std::to_string(sent) + "/" +
                                     std::to_string(words.size()) + " request words and " +
                                     std::to_string(reply.size()) + " reply words");
        if (reply[reply_words - 4] != route || reply.back() != sequence++)
            throw std::runtime_error("wrong AV11 route or sequence in reply envelope");
        const unsigned count = reply[reply_words - 2];
        if (count > payload_bytes) throw std::runtime_error("invalid AV11 payload count");
        Reply result{reply[reply_words - 3], {}};
        for (size_t i = 0; i < count; ++i)
            result.payload.push_back(reply[i / 4] >> (8 * (i % 4)));
        return result;
    }

    void flush() {
        const auto reply = request({}, reset);
        if (reply.flags != online || !reply.payload.empty())
            throw std::runtime_error("AV11 reset did not clear the codec");
    }

#ifdef AV11_COMPACT_TEST
    void verify_profile() {
        const auto reply = request({}, profile);
        if (reply.flags != online || reply.payload.size() != 40 ||
            reported_word(reply.payload, 0) != 0x31465250)
            throw std::runtime_error("missing AV11 cycle profile");
        const auto elapsed = reported_word(reply.payload, 1);
        if (!elapsed || reported_word(reply.payload, 7) > elapsed)
            throw std::runtime_error("invalid AV11 cycle profile");
    }
#endif

#ifdef AV1_DIAG_TEST
    void verify_diagnostics(const std::vector<uint8_t>& input, unsigned expected_status, bool worker_fault = false) {
        const auto reply = request({}, profile);
        if (reply.flags != online || reply.payload.size() != 120 ||
            reported_word(reply.payload, 0) != 0x31445641)
            throw std::runtime_error("missing AV11 diagnostic reply");
        const uint32_t status = reported_word(reply.payload, 3);
        const uint32_t required_flags = expected_status == 0 ? 0x3c0 : 0x150;
        const auto actual_status = status & 15;
        if ((worker_fault ? actual_status != 10 && actual_status != 11 : actual_status != expected_status) ||
            (status & required_flags) != required_flags ||
            (expected_status == 0 && (status & 0x30)) ||
            (expected_status != 0 && (status & 0x80)))
            throw std::runtime_error("unexpected AV11 diagnostic flags " + std::to_string(status));
        if (reported_word(reply.payload, 1) != input.size() ||
            reported_word(reply.payload, 2) != crc32(input) ||
            !std::equal(input.begin(), input.begin() + 8, reply.payload.begin() + 20))
            throw std::runtime_error("AV11 diagnostic handshake count, CRC or prefix differs");
        if (expected_status != 0) {
            const auto poll = request({});
            if (poll.flags != (online | codec_error) || !poll.payload.empty())
                throw std::runtime_error("diagnostic read consumed the codec fault");
            const auto repeated = request({}, profile);
            if (repeated.flags != online || repeated.payload != reply.payload)
                throw std::runtime_error("AV11 fault snapshot changed without reset");
        }
        if (expected_status == 0) {
            std::cout << "AV11 fingerprints";
            for (unsigned word = 21; word < 30; ++word)
                std::cout << ' ' << std::hex << reported_word(reply.payload, word);
            std::cout << std::dec << '\n';
        }
        const auto slice = reported_word(reply.payload, 8);
        if (bool(slice >> 31) != worker_fault)
            throw std::runtime_error("unexpected first slice fault availability");
        if (worker_fault) {
            const auto [payload, end] = first_slice_payload(input);
            const size_t bytes = end - payload;
            const size_t written = reported_word(reply.payload, 12) & 0xffff;
            const size_t consumed = reported_word(reply.payload, 13) & 0xffff;
            if ((slice & 0xffff) != 0 || ((slice >> 27) & 3) != (actual_status & 3) ||
                written != bytes || consumed > written || consumed == 0 ||
                reported_word(reply.payload, 14) != crc32({input.begin()+payload, input.begin()+payload+written}) ||
                reported_word(reply.payload, 15) != crc32({input.begin()+payload, input.begin()+payload+consumed}))
                throw std::runtime_error("first slice trace does not match accepted and consumed prefixes");
            const auto handoff = reported_word(reply.payload, 20);
            const size_t ram_prefix_count = handoff & 15;
            const size_t entropy_prefix_count = (handoff >> 4) & 15;
            const unsigned entropy_mask = (1u << std::min(consumed, size_t{8})) - 1;
            if (ram_prefix_count < std::min(consumed, size_t{8}) ||
                ram_prefix_count > std::min(written, size_t{8}) ||
                entropy_prefix_count != std::min(consumed, size_t{8}) ||
                !std::equal(reply.payload.begin()+64, reply.payload.begin()+64+ram_prefix_count,
                            input.begin()+payload) ||
                !std::equal(reply.payload.begin()+72, reply.payload.begin()+72+entropy_prefix_count,
                            input.begin()+payload) ||
                (((handoff >> 8) ^ (handoff >> 16)) & entropy_mask))
                throw std::runtime_error("RAM and spill trace differs from the simulated byte handoff");
            std::cout << "AV11 slice fault index=0 written=" << written
                      << " requests=" << (reported_word(reply.payload, 12) >> 16)
                      << " consumed=" << consumed << '\n';
        }
        std::cout << "AV11 diagnostics status=" << actual_status << " flags=" << status
                  << " bytes=" << input.size() << " crc32=" << crc32(input) << '\n';
    }
#endif

    std::vector<uint8_t> picture(const std::vector<uint8_t>& source, bool expect_error = false) {
        const uint64_t start = cycles;
        const uint32_t first_sequence = sequence;
        const uint64_t deadline = cycles + 250000000;
        size_t at = 0, output_windows = 0;
        bool input_pending = false;
        std::vector<uint8_t> result;
        std::vector<uint32_t> batch;
        while (cycles < deadline) {
            size_t length = input_pending ? 0 : std::min(source.size() - at, chunk_bytes);
            // Keep a final one-to-three-byte tail in byte-count mode.
            if (length > 65535) length &= ~size_t{3};
            const size_t next = at + length;
            const bool last_request = next == source.size() && next != at;
            if (batch_input && length && !last_request) {
                append_request(batch, {source.begin() + at, source.begin() + next}, no_reply);
                at = next;
                continue;
            }
            uint32_t qualifiers = last_request ? last : 0;
#ifdef AV11_COMPACT_TEST
            if (!full_output_drain || result.empty()) qualifiers |= compact;
#endif
            const auto reply = request({source.begin() + at, source.begin() + next}, qualifiers,
                                       std::move(batch));
            batch.clear();
            at = next;
            if (!(reply.flags & online) || reply.flags & ~(end | pending | codec_error | online))
                throw std::runtime_error("invalid AV11 status " + std::to_string(reply.flags));
            if (reply.flags & codec_error) {
                if (expect_error && !(reply.flags & end) && result.empty() && reply.payload.empty())
                    return {};
                throw std::runtime_error("ProRes decoder rejected a valid fixture");
            }
            if (!reply.payload.empty()) {
                if (at != source.size() || (reply.flags & pending) || expect_error)
                    throw std::runtime_error("AV1 output appeared before picture commit");
                ++output_windows;
                result.insert(result.end(), reply.payload.begin(), reply.payload.end());
            }
            input_pending = reply.flags & pending;
            if (reply.flags & end) {
                if (input_pending || result.empty() || expect_error)
                    throw std::runtime_error("AV11 marked an incomplete picture as done");
                std::cout << "AV11 input=" << source.size() << " output=" << result.size()
                          << " cycles=" << cycles - start << " exchanges=" << sequence - first_sequence
                          << " output_windows=" << output_windows << '\n';
                return result;
            }
        }
        throw std::runtime_error("AV11 picture timed out");
    }
};

std::vector<uint8_t> read_file(const char* path) {
    std::ifstream file(path, std::ios::binary);
    if (!file) throw std::runtime_error(std::string("could not open ") + path);
    return {std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>()};
}
}

int main(int argc, char** argv) try {
    if (argc < 4 || argc % 2)
        throw std::runtime_error("usage: replay OUTPUT INPUT.prores EXPECTED.obu [INPUT.prores EXPECTED.obu ...]");
    std::ofstream capture(argv[1], std::ios::binary);
    if (!capture) throw std::runtime_error("could not open capture");
    Bench bench;
    bench.flush();
#ifdef AV1_DIAG_TEST
    if (const auto before = bench.request({}, profile); before.flags != (online | 16) || !before.payload.empty())
        throw std::runtime_error("AV11 diagnostic reply was available before a picture");
    std::vector<uint8_t> malformed(36);
    malformed[3] = 36;
    malformed[4] = 'i';
    malformed[5] = 'c';
    malformed[6] = 'p';
    malformed[7] = '?';
    bench.picture(malformed, true);
    bench.verify_diagnostics(malformed, 1); // BAD_ATOM
    bench.flush();
    if (const auto after = bench.request({}, profile); after.flags != (online | 16) || !after.payload.empty())
        throw std::runtime_error("AV11 diagnostic snapshot persisted across reset");
#endif
    auto truncated = read_file(argv[2]);
    truncated.resize(truncated.size() / 2);
    bench.picture(truncated, true);
#ifdef AV1_DIAG_TEST
    bench.verify_diagnostics(truncated, 6); // BAD_LENGTH
#endif
    bench.flush();
#ifdef AV1_DIAG_TEST
    auto invalid_entropy = read_file(argv[2]);
    const auto [payload, end_slice] = first_slice_payload(invalid_entropy);
    std::fill(invalid_entropy.begin() + payload, invalid_entropy.begin() + end_slice, 0xff);
    bench.picture(invalid_entropy, true);
    bench.verify_diagnostics(invalid_entropy, 10, true);
    bench.flush();
#endif
    for (int i = 2; i < argc; i += 2) {
        const auto input = read_file(argv[i]);
        const auto output = bench.picture(input);
        const auto expected = read_file(argv[i + 1]);
        if (output != expected)
            throw std::runtime_error(std::string("AV1 byte mismatch for ") + argv[i] +
                                     " (" + std::to_string(output.size()) + " vs " +
                                     std::to_string(expected.size()) + " bytes)");
        capture.write(reinterpret_cast<const char*>(output.data()), output.size());
#ifdef AV1_DIAG_TEST
        bench.verify_diagnostics(input, 0);
#endif
#ifdef AV11_COMPACT_TEST
        bench.verify_profile();
#endif
    }
    if (!capture) throw std::runtime_error("could not write capture");
    std::cout << "AVANT_PRORES_AV1_STREAM_PASS\n";
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
