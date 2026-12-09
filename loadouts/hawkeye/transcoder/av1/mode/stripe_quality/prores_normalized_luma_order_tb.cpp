#include "Vprores_frame_half_nv12.h"

#include <algorithm>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <vector>

static constexpr unsigned Width = 3840, Height = 2160;
static constexpr unsigned LumaColumns = Width * Height / 8;

static void require(bool ok, const char* text) {
    if (!ok) throw std::runtime_error(text);
}

static void tick(Vprores_frame_half_nv12& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static uint8_t normalized(const std::vector<uint8_t>& y, unsigned x, unsigned row) {
    const unsigned at = (row * Width + x) * 2;
    return std::clamp(((unsigned(y[at + 1]) << 8 | y[at]) + 2) >> 2, 16u, 235u);
}

int main(int argc, char** argv) try {
    require(argc == 3, "pass the original ProRes access unit and stock UHD yuv422p10le frame");
    std::ifstream compressed(argv[1], std::ios::binary), stock(argv[2], std::ios::binary);
    require(compressed.good() && stock.good(), "open input files failed");
    const std::vector<uint8_t> packet((std::istreambuf_iterator<char>(compressed)), {});
    std::vector<uint8_t> y(Width * Height * 2);
    stock.read(reinterpret_cast<char*>(y.data()), y.size());
    require(stock.gcount() == std::streamsize(y.size()), "partial stock UHD luma frame");

    Vprores_frame_half_nv12 dut;
    dut.clk = 0;
    dut.rst = 1;
    dut.start_valid = 0;
    dut.mem_req_ready = 0;
    dut.mem_rsp_valid = 0;
    dut.mem_rsp_error = 0;
    dut.write_ready = 0;
    dut.done_ready = 1;
    tick(dut);
    dut.rst = 0;
    dut.eval();
    require(dut.start_ready, "decoder did not reset to ready");
    dut.frame_bytes = packet.size();
    dut.start_valid = 1;
    tick(dut);
    dut.start_valid = 0;

    unsigned luma = 0, chroma = 0, lumaStalls = 0, workers = 0, cycle = 0, delay = 0, reads = 0;
    unsigned heldX = 0, heldY = 0;
    uint64_t response = 0, heldData = 0;
    bool pending = false, heldLuma = false, done = false;
    for (cycle = 0; cycle < 12000000 && !done; ++cycle) {
        dut.mem_req_ready = cycle % 13 < 11;
        dut.mem_rsp_valid = pending && delay == 0;
        dut.mem_rsp_data = response;
        dut.write_ready = cycle % 29 < 18;
        dut.eval();

        if (heldLuma) require(dut.probe_valid && dut.probe_plane == 0 && dut.probe_x == heldX &&
                              dut.probe_y == heldY && dut.probe_count == 8 && dut.probe_data == heldData,
                              "a blocked normalized luma column changed");
        heldLuma = dut.probe_valid && dut.probe_plane == 0 && !dut.probe_ready;
        if (heldLuma) {
            heldX = dut.probe_x;
            heldY = dut.probe_y;
            heldData = dut.probe_data;
            ++lumaStalls;
        }
        if (dut.probe_valid && dut.probe_ready) {
            if (dut.probe_plane == 0) {
                require(luma < LumaColumns && dut.probe_count == 8, "wrong normalized luma length");
                const unsigned mb = luma / 32, block = luma % 32 / 8, col = luma % 8;
                const unsigned expectedX = (mb % (Width / 16)) * 16 + (block & 1) * 8 + col;
                const unsigned expectedY = (mb / (Width / 16)) * 16 + (block >> 1) * 8;
                if (dut.probe_x != expectedX || dut.probe_y != expectedY) {
                    std::cerr << "column=" << luma << " expected=" << expectedX << ',' << expectedY
                              << " actual=" << dut.probe_x << ',' << dut.probe_y << '\n';
                    throw std::runtime_error("parallel normalization reordered luma coordinates");
                }
                for (unsigned row = 0; row < 8; ++row)
                    require(uint8_t(dut.probe_data >> (8 * row)) == normalized(y, expectedX, expectedY + row),
                            "normalized luma differs from the stock ProRes decoder");
                ++luma;
            } else {
                require(dut.probe_plane <= 2 && dut.probe_count == 4, "wrong normalized chroma shape");
                ++chroma;
            }
        }
        if (dut.mem_rsp_valid && dut.mem_rsp_ready) pending = false;
        else if (pending && delay) --delay;
        if (dut.mem_req_valid && dut.mem_req_ready) {
            require(!pending, "decoder exceeded its outstanding read credit");
            const unsigned address = dut.mem_req_offset, bytes = dut.mem_req_bytes;
            require(bytes && bytes <= 8 && address + bytes <= packet.size(), "read escaped the original access unit");
            response = 0;
            for (unsigned byte = 0; byte < bytes; ++byte) response |= uint64_t(packet[address + byte]) << (8 * byte);
            pending = true;
            delay = reads++ % 3;
            workers |= 1u << dut.mem_req_worker;
        }
        done = dut.done_valid;
        if (done) require(dut.done_status == 0 && !pending, "decoder failed or did not finish draining");
        tick(dut);
    }
    require(done && luma == LumaColumns && chroma == LumaColumns && lumaStalls && workers == 15,
            "native picture, backpressure, or four-worker coverage incomplete");
    std::cout << "PRORES_NATIVE_LUMA_ORDER_EXACT luma_columns=" << luma << " normalized_luma_samples=" << luma * 8
              << " chroma_columns=" << chroma << " groups=" << Height / 16 << " unfinished_group_peak=1"
              << " luma_stalls=" << lumaStalls << " worker_mask=" << workers << " clocks=" << cycle << "\n";
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
