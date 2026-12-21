#include "Vavc_pcm_nv12_packet.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <iterator>
#include <optional>
#include <stdexcept>
#include <vector>

#ifndef AVC_TEST_WIDTH
#define AVC_TEST_WIDTH 2560
#define AVC_TEST_HEIGHT 1440
#define AVC_TEST_PLANAR 1
#endif

constexpr unsigned width = AVC_TEST_WIDTH, height = AVC_TEST_HEIGHT;
constexpr unsigned y_bytes = width * height, c_bytes = y_bytes / 4;
constexpr unsigned output_addr = 0x800000;
constexpr unsigned frame_bytes = y_bytes + 2 * c_bytes;

void check(bool condition, const char* message) {
    if (!condition)
        throw std::runtime_error(message);
}

std::vector<uint8_t> file(const char* path) {
    std::ifstream stream(path, std::ios::binary);
    check(stream.good(), "could not open fixture");
    return {std::istreambuf_iterator<char>(stream), std::istreambuf_iterator<char>()};
}

void edge(Vavc_pcm_nv12_packet& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

int main(int argc, const char** argv) try {
    check(argc == 3, "usage: surface_writer INPUT.h264 REFERENCE.i420");
    const auto input = file(argv[1]);
    const auto reference = file(argv[2]);
    check(input.size() < output_addr && reference.size() >= frame_bytes, "invalid fixture extent");
    std::vector<uint8_t> memory(output_addr + frame_bytes + 32, 0xdc);
    std::copy(input.begin(), input.end(), memory.begin());

    Vavc_pcm_nv12_packet dut;
    dut.clk = 0;
    dut.rst = 1;
    dut.cmd_valid = dut.cmd_slot = dut.dual_packet = dut.done_ready = 0;
    edge(dut);
    dut.rst = 0;
    dut.cmd_valid = 1;
    dut.cmd_bytes = input.size();
    dut.eval();
    check(dut.cmd_ready, "decoder did not become ready");
    edge(dut);
    dut.cmd_valid = 0;

    std::deque<unsigned> reads;
    std::deque<uint64_t> completions;
    std::optional<unsigned> aw;
    std::optional<std::array<uint32_t, 8>> w;
    unsigned writes = 0;
    for (uint64_t cycle = 0; cycle < 4 * input.size(); cycle++) {
        dut.arready = cycle % 11 != 0;
        dut.rvalid = !reads.empty() && cycle % 7 != 0;
        dut.rlast = 1;
        dut.rresp = 0;
        if (dut.rvalid) {
            const unsigned address = reads.front();
            for (unsigned lane = 0; lane < 8; lane++) {
                dut.rdata[lane] = 0;
                for (unsigned byte = 0; byte < 4; byte++)
                    dut.rdata[lane] |= uint32_t(memory[address + 4 * lane + byte]) << (8 * byte);
            }
        }
        dut.awready = !aw && cycle % 5 != 0;
        dut.wready = !w && cycle % 6 != 0;
        dut.bvalid = !completions.empty() && cycle >= completions.front();
        dut.bresp = 0;
        dut.eval();
        if (dut.rvalid && dut.rready)
            reads.pop_front();
        if (dut.arvalid && dut.arready) {
            check(dut.araddr < input.size() && !dut.arlen && !(dut.araddr & 31), "unexpected read aperture");
            reads.push_back(dut.araddr);
        }
        if (dut.awvalid && dut.awready) {
            check(dut.awaddr >= output_addr && dut.awaddr < output_addr + frame_bytes && !(dut.awaddr & 31),
                  "unexpected write aperture");
            aw = dut.awaddr;
        }
        if (dut.wvalid && dut.wready) {
            check(dut.wstrb == 0xffffffff, "unexpected partial write");
            w.emplace();
            std::copy_n(&dut.wdata[0], 8, w->begin());
        }
        if (dut.bvalid && dut.bready)
            completions.pop_front();
        if (aw && w) {
            for (unsigned lane = 0; lane < 8; lane++) {
                for (unsigned byte = 0; byte < 4; byte++)
                    memory[*aw + 4 * lane + byte] = (*w)[lane] >> (8 * byte);
            }
            aw.reset();
            w.reset();
            completions.push_back(cycle + 16);
            writes++;
        }
        if (dut.done_valid) {
            check(dut.done_status == 0 && dut.surface_valid && dut.published_base == output_addr,
                  "invalid decoded surface completion");
            check(reads.empty() && completions.empty() && !aw && !w && writes == frame_bytes / 32,
                  "surface became visible before the final DDR fence");
            for (unsigned offset = 0; offset < frame_bytes; offset++) {
                unsigned source = offset;
                if (!AVC_TEST_PLANAR && offset >= y_bytes) {
                    const unsigned chroma = offset - y_bytes;
                    source = y_bytes + (chroma % 2) * c_bytes + chroma / 2;
                }
                check(memory[output_addr + offset] == reference[source], "wrong decoded surface sample");
            }
            check(memory[output_addr - 1] == 0xdc && memory[output_addr + frame_bytes] == 0xdc,
                  "surface guard changed");
            std::cout << width << 'x' << height << (AVC_TEST_PLANAR ? " I420 " : " NV12 ")
                      << writes << " fenced writes, " << cycle << " cycles, exact PASS\n";
            return 0;
        }
        edge(dut);
    }
    throw std::runtime_error("surface writer timed out");
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
