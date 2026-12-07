// SPDX-License-Identifier: 0BSD
#include "Vgop_axi_tb.h"

#include <algorithm>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <random>
#include <stdexcept>
#include <vector>

#ifdef PRORES_TEST
constexpr bool prores = true;
#else
constexpr bool prores = false;
#endif

#ifdef PRORES_DIRECT_SUM_TEST
constexpr bool direct_sum = true;
#else
constexpr bool direct_sum = false;
#endif

static std::vector<uint8_t> read_file(const char *name) {
    std::ifstream file(name, std::ios::binary);
    if (!file) throw std::runtime_error(std::string("cannot open ") + name);
    return {std::istreambuf_iterator<char>(file), {}};
}

static void tick(Vgop_axi_tb &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static uint32_t word_at(const std::vector<uint8_t> &bytes, size_t at) {
    uint32_t word = 0;
    for (unsigned lane = 0; lane < 4; ++lane)
        word |= uint32_t(bytes.at(at + lane)) << (8 * lane);
    return word;
}

static void append_word(std::vector<uint8_t> &bytes, uint32_t word) {
    for (unsigned lane = 0; lane < 4; ++lane) bytes.push_back(word >> (8 * lane));
}

static unsigned crc10(const std::vector<uint8_t> &input) {
    unsigned crc = 0;
    for (uint8_t byte : input) {
        crc ^= unsigned(byte) << 2;
        for (int bit = 0; bit < 8; ++bit)
            crc = ((crc << 1) & 0x3ff) ^ ((crc & 0x200) ? 0x233 : 0);
    }
    return crc;
}

int main(int argc, char **argv) try {
    if (argc < 5 || argc % 2 != 1)
        throw std::runtime_error("usage: natural_tb reference.nv12 capture.obu packet expected.obu [...]");
    const auto pixels = read_file(argv[1]);
    std::ofstream capture(argv[2], std::ios::binary);
    if (!capture) throw std::runtime_error("cannot open AV1 capture");
#ifdef PRORES_EARLY_SCALE_TEST
    constexpr size_t frame_bytes = 1920 * 1080 * 3 / 2;
#else
    constexpr size_t frame_bytes = 3840 * 2160 * 3 / 2;
#endif
    if (pixels.size() != frame_bytes * ((argc - 3) / 2))
        throw std::runtime_error("wrong raster oracle length");

    Vgop_axi_tb dut;
    dut.clk = 0;
    dut.rst = 1;
    dut.rx_valid = 0;
    dut.tx_ready = 0;
    dut.eval();
    tick(dut);
    dut.rst = 0;
    std::mt19937 random(81751);
    size_t pixel_offset = 0;
    for (int arg = 3; arg < argc; arg += 2) {
        const auto input = read_file(argv[arg]);
        const auto expected = read_file(argv[arg + 1]);
        std::vector<uint8_t> request = prores ? std::vector<uint8_t>{'P', 'R', 'O', 'R'} :
            std::vector<uint8_t>{'G', 'O', 'P', uint8_t(arg == 3 ? '0' : '+')};
        append_word(request, input.size());
        request.insert(request.end(), input.begin(), input.end());
        request.resize((request.size() + 3) & ~size_t(3));
        std::vector<uint8_t> result;
        std::vector<bool> addressed_seen(direct_sum ? frame_bytes / 4 : 0);
        size_t offset = 0;
        unsigned cycles = 0;
        bool offer = false;
        while (result.size() < 16384) {
            if (++cycles > 20'000'000) throw std::runtime_error("timed out awaiting reply");
            if (offset < request.size() && random() % 8 != 0) offer = true;
            dut.rx_valid = offer;
            dut.rx_data = offer ? word_at(request, offset) : 0;
            dut.rx_be = 15;
            dut.tx_ready = random() % 8 != 0;
            dut.eval();
            if (dut.rx_valid && dut.rx_ready) {
                offset += 4;
                offer = false;
            }
            if (dut.decoded_accept) {
                uint32_t expected_word = 0;
                if (direct_sum) {
                    constexpr size_t luma = 1920 * 1080;
                    const size_t x = dut.decoded_x, y = dut.decoded_y, plane = dut.decoded_plane;
                    const size_t frame_at = frame_bytes * ((arg - 3) / 2);
                    if (plane > 2 || x % 4 || x >= (plane == 0 ? 1920 : 960) ||
                        y >= (plane == 0 ? 1080 : 540))
                        throw std::runtime_error("invalid addressed HD pixel");
                    const size_t word = plane == 0 ? (y * 1920 + x) / 4 :
                        luma / 4 + (plane - 1) * luma / 16 + (y * 960 + x) / 4;
                    if (addressed_seen.at(word)) throw std::runtime_error("duplicate addressed HD pixel");
                    addressed_seen[word] = true;
                    if (plane == 0) {
                        expected_word = word_at(pixels, frame_at + y * 1920 + x);
                    } else {
                        const size_t start = frame_at + luma + y * 1920 + 2 * x + plane - 1;
                        for (size_t lane = 0; lane < 4; ++lane)
                            expected_word |= uint32_t(pixels.at(start + 2 * lane)) << (8 * lane);
                    }
                } else {
                    expected_word = word_at(pixels, pixel_offset);
                }
                if (dut.decoded_data != expected_word) {
                    std::cerr << "raster byte " << pixel_offset << " cycle " << cycles << " expected 0x"
                              << std::hex << expected_word << ", got 0x" << dut.decoded_data << '\n';
                    throw std::runtime_error("decoded pixels differ");
                }
                pixel_offset += 4;
            }
            if (dut.tx_valid && dut.tx_ready) {
                append_word(result, dut.tx_data);
                if (bool(dut.tx_last) != (result.size() % 512 == 0))
                    throw std::runtime_error("unexpected FT601 packet boundary");
            }
            tick(dut);
        }
        const size_t footer = result.size() - 12;
        const size_t length = word_at(result, footer + 8);
        if (word_at(result, footer) != 0x31564354 || word_at(result, footer + 4) != 0)
            throw std::runtime_error("codec returned status " + std::to_string(word_at(result, footer + 4)));
        if (length != expected.size() || length > footer ||
            !std::equal(expected.begin(), expected.end(), result.begin()))
            throw std::runtime_error("AV1 bytes differ from the SCU200 capture");
        const size_t profile = footer - 24;
        const uint32_t captured = word_at(result, profile + 4), surface = word_at(result, profile + 12);
        if (word_at(result, profile) != 0x31465250 || (captured & 0x3ffff) != input.size() ||
            (word_at(result, profile + 20) == 0) != direct_sum)
            throw std::runtime_error("wrong natural-color profile counts");
        if (prores) {
            const uint32_t detail = word_at(result, profile + 8);
            const auto begin = pixels.begin() + frame_bytes * ((arg - 3) / 2);
            if (!direct_sum && surface >> 22 != crc10(std::vector<uint8_t>(begin, begin + frame_bytes)))
                throw std::runtime_error("wrong raster CRC");
            std::cout << "raster CRC " << (surface >> 22) << "\n";
            if ((surface & 0x3fffff) != frame_bytes / 4 || (word_at(result, profile + 16) == 0) != direct_sum ||
                captured >> 18 != crc10(input) || (detail >> 20) != 3840 ||
                ((detail >> 8) & 0xfff) != 2160 || (detail & 15) != 0)
                throw std::runtime_error("wrong ProRes profile counts");
        } else if (captured >> 18 != crc10(input) || surface >> 22 != (arg == 3 ? crc10(input) : 0) ||
                   (word_at(result, profile + 8) & 0x3ffff) != (arg == 3 ? input.size() : 0) ||
                   (surface & 0x3fffff) != (arg == 3 ? frame_bytes / 4 : 0)) {
            throw std::runtime_error("wrong HEVC profile counts");
        }
        if (offset != request.size() || pixel_offset != frame_bytes * ((arg - 3) / 2 + 1))
            throw std::runtime_error("request or decoded frame was truncated");
        capture.write(reinterpret_cast<const char *>(result.data()), length);
        std::cout << "Matched " << input.size() << (prores ? " ProRes bytes, " : " HEVC bytes, ") << frame_bytes
                  << " decoded bytes and " << length << " AV1 bytes in " << cycles << " cycles\n";
    }
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
