#include "Vavc_uhd_p_packed_reconstruct.h"
#include "p_group_fixture.hpp"

#include <iostream>

namespace {
using namespace p_group_fixture;

void check(bool pass, const char* message) {
    if (!pass) throw std::runtime_error(message);
}

struct PictureParameters {
    std::array<uint8_t, 64> luma;
    std::array<uint8_t, 16> luma4, cb, cr;
    int cb_offset, cr_offset;
};

struct NativeBlock {
    Block motion;
    unsigned qp;
    bool transform4;
    std::array<uint8_t, 384> reconstruction;
    std::vector<std::array<int, 64>> coefficients;
};

template <typename Data>
void read_bytes(std::istream& input, Data& data) {
    std::string hex;
    check(bool(input >> hex) && hex.size() == 2 * data.size(), "invalid original byte vector");
    for (unsigned i = 0; i < data.size(); ++i) data[i] = std::stoul(hex.substr(2 * i, 2), nullptr, 16);
}

std::vector<NativeBlock> read_vectors(const char* path, PictureParameters& weights) {
    std::ifstream source(path);
    read_bytes(source, weights.luma);
    read_bytes(source, weights.luma4);
    read_bytes(source, weights.cb);
    read_bytes(source, weights.cr);
    check(bool(source >> weights.cb_offset >> weights.cr_offset), "missing source chroma offset");
    std::vector<NativeBlock> result;
    NativeBlock block{};
    while (source >> block.motion.x) {
        check(bool(source >> block.motion.y >> block.motion.shape >> block.motion.handle), "invalid source block geometry");
        for (auto& part : block.motion.motion) check(bool(source >> part.x >> part.y), "missing source partition motion");
        check(bool(source >> block.qp >> block.transform4), "missing native transform or QP");
        read_bytes(source, block.reconstruction);
        block.coefficients.resize(block.transform4 ? 26 : 14);
        for (auto& slot : block.coefficients)
            for (auto& value : slot) check(bool(source >> value), "incomplete signed residual slots");
        result.push_back(block);
    }
    check(source.eof() && !result.empty(), "original macroblock fixture incomplete");
    return result;
}

void tick(Vavc_uhd_p_packed_reconstruct& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void drive_weights(Vavc_uhd_p_packed_reconstruct& dut, const PictureParameters& params) {
    auto pack = [](auto& port, const auto& bytes) {
        for (unsigned i = 0; i < bytes.size(); i += 4)
            port[i / 4] = uint32_t(bytes[i]) | uint32_t(bytes[i + 1]) << 8 |
                          uint32_t(bytes[i + 2]) << 16 | uint32_t(bytes[i + 3]) << 24;
    };
    pack(dut.luma_weights, params.luma);
    pack(dut.luma4_weights, params.luma4);
    pack(dut.cb_weights, params.cb);
    pack(dut.cr_weights, params.cr);
    dut.cb_offset = params.cb_offset & 63;
    dut.cr_offset = params.cr_offset & 63;
}

struct Memory {
    const std::vector<uint8_t>& data;
    std::array<unsigned, 3> beats{};
    bool pending = false;
    unsigned due = 0;

    void offer(Vavc_uhd_p_packed_reconstruct& dut, unsigned cycle, unsigned gap, bool fault) const {
        dut.fetch_ready = !pending && (!gap || cycle % 7 >= 2);
        dut.fetch_response_valid = pending && cycle >= due;
        dut.fetch_response_error = dut.fetch_response_valid && fault;
    }

    void advance(Vavc_uhd_p_packed_reconstruct& dut, unsigned cycle, unsigned gap, unsigned handle) {
        if (dut.fetch_response_valid && dut.fetch_response_ready) pending = false;
        if (!(dut.fetch_valid && dut.fetch_ready)) return;
        const unsigned plane = dut.fetch_plane;
        const unsigned width = plane ? picture_width / 2 : picture_width;
        const unsigned height = plane ? picture_height / 2 : picture_height;
        check(!pending && plane < 3 && dut.fetch_handle == handle && dut.fetch_x % 32 == 0 &&
              dut.fetch_x + 32 <= width && dut.fetch_y < height, "invalid aligned reference beat");
        const unsigned base = plane ? luma_bytes + (plane - 1) * luma_bytes / 4 : 0;
        const unsigned offset = base + dut.fetch_y * width + dut.fetch_x;
        for (unsigned word = 0; word < 8; ++word) {
            dut.fetch_response_data[word] = 0;
            for (unsigned lane = 0; lane < 4; ++lane)
                dut.fetch_response_data[word] |= uint32_t(data[offset + word * 4 + lane]) << (lane * 8);
        }
        ++beats[plane];
        due = cycle + 1 + (gap ? cycle % (gap + 1) : 0);
        pending = true;
    }
};

enum class Failure { none, reference, entropy };

struct Counters {
    unsigned chunks = 0, samples = 0, cycles = 0;
};

Counters replay(Vavc_uhd_p_packed_reconstruct& dut, const NativeBlock& block,
                Memory& memory, unsigned gap, Failure fault) {
    Counters result;
    bool started = false, header_sent = false, end_sent = false, ended = false;
    bool coefficient_pending = false;
    unsigned coefficient = 0;
    drive_block(dut, block.motion);
    dut.qp = block.qp;
    dut.luma_transform4 = block.transform4;
    for (unsigned cycle = 0; !ended; ++cycle) {
        check(cycle < 30000, "packed predictor and residual collector timed out");
        dut.start_valid = !started;
        dut.header_valid = started && !header_sent && fault != Failure::entropy;
        dut.coefficient_valid = header_sent && coefficient < block.coefficients.size() &&
                                (coefficient_pending || !gap || cycle % (gap + 1) == 1);
        dut.coefficient_index = coefficient;
        if (dut.coefficient_valid) {
            const auto& levels = block.coefficients[coefficient];
            for (unsigned word = 0; word < 32; ++word)
                dut.coefficient_levels[word] = uint32_t(uint16_t(levels[2 * word])) |
                                               uint32_t(uint16_t(levels[2 * word + 1])) << 16;
        }
        dut.end_valid = started && !end_sent && (fault == Failure::entropy || coefficient == block.coefficients.size());
        dut.end_error = dut.end_valid && fault == Failure::entropy;
        dut.out_ready = !gap || cycle % 13 >= 4;
        memory.offer(dut, cycle, gap, fault == Failure::reference);
        dut.eval();

        if (dut.start_valid && dut.start_ready) started = true;
        if (dut.header_valid && dut.header_ready) header_sent = true;
        coefficient_pending = dut.coefficient_valid && !dut.coefficient_ready;
        if (dut.coefficient_valid && dut.coefficient_ready) ++coefficient;
        if (dut.end_valid && dut.end_ready) end_sent = true;
        if (dut.out_valid) {
            if (fault != Failure::none) {
                check(dut.out_error && dut.out_last && result.chunks == 0, "error exposed a partial reconstructed image");
            } else {
                check(!dut.out_error && dut.out_index == result.chunks && dut.out_last == (result.chunks == 11),
                      "unexpected reconstructed chunk, ordering, or status");
                const unsigned plane = result.chunks < 4 ? 0 : 1 + (result.chunks - 4) / 4;
                const unsigned size = plane ? 4 : 8;
                const unsigned stride = 2 * size;
                const unsigned origin = size * (result.chunks % 2) + size * stride * (result.chunks / 2 % 2);
                const unsigned base = plane ? 192 + 64 * plane : 0;
                for (unsigned i = 0; i < size * size; ++i) {
                    const auto byte = uint8_t(dut.out_pixels[i / 4] >> (8 * (i % 4)));
                    const auto expected = block.reconstruction[base + origin + stride * (i / size) + i % size];
                    if (byte != expected)
                        throw std::runtime_error("original reconstructed sample differs at chunk " + std::to_string(result.chunks) +
                                                 " sample " + std::to_string(i));
                }
                if (dut.out_ready) result.samples += size * size;
            }
            if (dut.out_ready) {
                ++result.chunks;
                ended = dut.out_last;
            }
        }
        memory.advance(dut, cycle, gap, block.motion.handle);
        tick(dut);
        result.cycles = cycle + 1;
    }
    check(started && end_sent && (fault == Failure::entropy || (header_sent && coefficient == block.coefficients.size())) &&
          !memory.pending && !dut.out_valid, "packed reconstruction left a live transfer after the terminal output");
    return result;
}
}

int main(int argc, char** argv) try {
    check(argc == 3, "expected the original I420 reference and reconstructed macroblock fixtures");
    std::ifstream surface(argv[1], std::ios::binary);
    std::vector<uint8_t> reference(luma_bytes * 3 / 2);
    check(bool(surface.read(reinterpret_cast<char*>(reference.data()), reference.size())) &&
          surface.peek() == std::char_traits<char>::eof(), "expected exactly one contiguous original UHD I420 frame");
    PictureParameters weights{};
    const auto blocks = read_vectors(argv[2], weights);
    for (unsigned gap : {0, 3}) {
        Vavc_uhd_p_packed_reconstruct dut;
        dut.reset = 1;
        dut.start_valid = dut.invalidate_valid = dut.header_valid = dut.coefficient_valid = dut.end_valid = dut.end_error = 0;
        dut.fetch_ready = dut.fetch_response_valid = dut.fetch_response_error = dut.out_ready = 0;
        tick(dut);
        dut.reset = 0;
        drive_weights(dut, weights);
        Memory memory{reference};
        Counters totals;
        for (const auto& block : blocks) {
            const auto checked = replay(dut, block, memory, gap, Failure::none);
            totals.chunks += checked.chunks;
            totals.samples += checked.samples;
            totals.cycles += checked.cycles;
        }
        auto isolated = blocks.front();
        isolated.motion.handle += 1;
        Memory faults{reference};
        const auto reference_error = replay(dut, isolated, faults, gap, Failure::reference);
        const auto first_retry = replay(dut, isolated, faults, gap, Failure::none);
        const auto entropy_error = replay(dut, isolated, faults, gap, Failure::entropy);
        const auto second_retry = replay(dut, isolated, faults, gap, Failure::none);
        check(reference_error.chunks == 1 && entropy_error.chunks == 1 &&
              first_retry.samples == 384 && second_retry.samples == 384, "reconstruction did not recover after a terminal error");
        std::cout << gap << ' ' << blocks.size() << ' ' << totals.samples << ' ' << totals.chunks << ' ' << totals.cycles;
        for (unsigned count : memory.beats) std::cout << ' ' << count;
        std::cout << ' ' << reference_error.chunks << ' ' << entropy_error.chunks << ' ' << 2 << '\n';
    }
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
