// SPDX-License-Identifier: 0BSD
#ifdef GOP_TEST
#include "Vgop_axi_tb.h"
using Protocol = Vgop_axi_tb;
#else
#include "Vavant_codec_protocol.h"
using Protocol = Vavant_codec_protocol;
#endif

#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <iterator>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

static void tick(Protocol &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static void require(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}

static void append_word(std::vector<uint8_t> &bytes, uint32_t word) {
    for (unsigned shift = 0; shift < 32; shift += 8) bytes.push_back(word >> shift);
}

static uint32_t word_at(const std::vector<uint8_t> &bytes, size_t offset) {
    uint32_t word = 0;
    for (unsigned i = 0; i < 4; ++i) word |= uint32_t(bytes.at(offset + i)) << (8 * i);
    return word;
}

static std::vector<uint8_t> transact(Protocol &dut, std::vector<uint8_t> request,
                                     size_t reply_size) {
    request.resize((request.size() + 3) & ~size_t(3));
    std::mt19937 random(81751);
    std::vector<uint8_t> result;
    size_t offset = 0;
    bool offer = false;
    for (unsigned cycles = 0; result.size() < reply_size; ++cycles) {
        require(cycles < 18'000'000, "protocol response timeout");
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
        if (dut.tx_valid && dut.tx_ready) {
            append_word(result, dut.tx_data);
            require(bool(dut.tx_last) == (reply_size == 4 || result.size() % 512 == 0), "TX group boundary");
        }
        tick(dut);
    }
    require(offset == request.size(), "request was not consumed");
    return result;
}

int main(int argc, char **argv) try {
    require(argc >= 4 && argc % 2 == 0, "usage: protocol_tb output.obu input0.hevc reference0.obu [...]");
    Protocol dut;
    dut.clk = 0;
    dut.rst = 1;
    dut.rx_valid = 0;
    dut.tx_ready = 0;
    dut.eval();
    tick(dut);
    dut.rst = 0;
    std::vector<uint8_t> echo{'E', 'C', 'H', 'O', 0x12, 0x34, 0x56, 0x78};
    require(word_at(transact(dut, echo, 4), 0) == word_at(echo, 4), "echo mismatch");

#ifdef GOP_TEST
    const unsigned bursts = std::getenv("AVANT_WRITE_BEATS") && std::string(std::getenv("AVANT_WRITE_BEATS")) == "4" ? 4 : 1;
    std::vector<uint8_t> select_mode{'B', 'U', 'R', 'S'};
    append_word(select_mode, bursts == 4);
    require(word_at(transact(dut, select_mode, 4), 0) == (0x42555200u | (bursts == 4)),
            "write mode was not acknowledged");
    // Orphan P is rejected without feeding the AXI codec.
    std::vector<uint8_t> orphan{'G', 'O', 'P', '+', 1, 0, 0, 0, 0};
    auto rejection = transact(dut, orphan, 8192);
    require(word_at(rejection, 8180) == 0x31564354 && word_at(rejection, 8184) == 0xe6,
            "orphan continuation did not get the expected status");
#endif
    std::ofstream output(argv[1], std::ios::binary);
    for (int arg = 2; arg < argc; arg += 2) {
        std::ifstream source(argv[arg], std::ios::binary);
        std::ifstream reference(argv[arg + 1], std::ios::binary);
        require(source.good() && reference.good() && output.good(), "cannot open fixture or output");
        std::vector<uint8_t> input{std::istreambuf_iterator<char>(source), {}};
        std::vector<uint8_t> expected{std::istreambuf_iterator<char>(reference), {}};
#ifdef GOP_TEST
        // Run IDR, P, then start over at that IDR to exercise early GOP restart.
        if (arg == 6) {
            std::ifstream original(argv[2], std::ios::binary);
            std::vector<uint8_t> restart_input{std::istreambuf_iterator<char>(original), {}};
            std::vector<uint8_t> restart{'G', 'O', 'P', '0'};
            append_word(restart, restart_input.size());
            restart.insert(restart.end(), restart_input.begin(), restart_input.end());
            require(word_at(transact(dut, restart, 8192), 8184) == 0, "interrupted GOP did not restart");
            // Resume this fixture's second P after submitting its first P again.
            std::ifstream first_p(argv[4], std::ios::binary);
            std::vector<uint8_t> p_data{std::istreambuf_iterator<char>(first_p), {}};
            std::vector<uint8_t> next{'G', 'O', 'P', '+'};
            append_word(next, p_data.size());
            next.insert(next.end(), p_data.begin(), p_data.end());
            require(word_at(transact(dut, next, 8192), 8184) == 0, "first P after restart did not finish");
        }
        std::vector<uint8_t> request{'G', 'O', 'P', ((arg - 2) / 2) % 3 == 0 ? uint8_t('0') : uint8_t('+')};
#else
        std::vector<uint8_t> request{'H', 'E', 'V', 'C'};
#endif
        append_word(request, input.size());
        request.insert(request.end(), input.begin(), input.end());
        auto reply = transact(dut, request, 8192);
        uint32_t status = word_at(reply, 8184);
        require(word_at(reply, 8180) == 0x31564354, "reply footer marker mismatch");
        if (status != 0) {
            std::cerr << argv[arg] << " codec status 0x" << std::hex << status << '\n';
            return 1;
        }
        require(word_at(reply, 8188) == expected.size(), "AV1 payload length mismatch");
#ifdef GOP_TEST
        const auto cycles = word_at(reply, 8160);
        const auto read_wait = word_at(reply, 8164);
        const auto write_wait = word_at(reply, 8168);
        const auto drain_wait = word_at(reply, 8172);
        const auto write_bursts = word_at(reply, 8176);
        require(word_at(reply, 8156) == 0x31465250u && cycles > 0,
                "profile signature or codec cycle count missing");
        require(read_wait + write_wait + drain_wait <= cycles && (read_wait != 0) == (((arg - 2) / 2) % 3 != 0),
                "profile wait counts do not match the picture type or total");
        require(write_bursts == (3840 * 2160 * 3 / 2 / 32) / bursts,
                "unexpected number of write bursts for a full picture");
        std::cout << "beats=" << bursts << " cycles=" << cycles << " ref_wait=" << read_wait
                  << " write_wait=" << write_wait << " drain=" << drain_wait << " ";
#endif
        reply.resize(expected.size());
        require(reply == expected, "AV1 bytes differ from reference");
        output.write(reinterpret_cast<const char *>(reply.data()), reply.size());
        std::cout << argv[arg] << " matched " << reply.size() << " AV1 bytes\n";
    }
    require(output.good(), "could not write output");
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
