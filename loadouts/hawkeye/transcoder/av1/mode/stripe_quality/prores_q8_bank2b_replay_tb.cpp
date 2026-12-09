#include "Vprores_q8_bank2b_replay.h"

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

static constexpr unsigned InY = 3840 * 2160, OutW = 1920, OutY = OutW * 1080;
static constexpr unsigned LineBytes = 32, BoxBytes = 3 * OutY / 2, FrameLines = BoxBytes / LineBytes;
static constexpr uint64_t SurfaceBase = 0x1c0020000ULL;
using Line = std::array<uint32_t, 8>;

static void require(bool ok, const char* text) {
    if (!ok) throw std::runtime_error(text);
}

static void tick(Vprores_q8_bank2b_replay& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static unsigned stripe_for_line(unsigned line) {
    return line < OutY / LineBytes ? line / (64 * 60) : (line - OutY / LineBytes) / (32 * 60);
}

static uint8_t ref_surface(const std::vector<uint8_t>& reference, unsigned offset) {
    return offset < OutY ? reference[InY + BoxBytes + offset] : reference[InY + offset];
}

struct Response {
    unsigned line;
    unsigned available;
};

static void run(Vprores_q8_bank2b_replay& dut, const std::vector<uint8_t>& packet,
                const std::vector<uint8_t>& reference, bool stalls, bool injectError) {
    dut.clk = 0;
    dut.rst = 1;
    dut.start_valid = 0;
    dut.mem_req_ready = 0;
    dut.mem_rsp_valid = 0;
    dut.mem_rsp_error = 0;
    dut.awready = 0;
    dut.wready = 0;
    dut.bvalid = 0;
    dut.bresp = 0;
    dut.bid = 0;
    dut.done_ready = 0;
    tick(dut);
    dut.rst = 0;
    dut.frame_bytes = packet.size();
    dut.surface_base = SurfaceBase;
    dut.eval();
    require(dut.start_ready, "Bank 2B replay did not reset to ready");
    dut.start_valid = 1;
    tick(dut);
    dut.start_valid = 0;

    std::optional<uint64_t> address, heldAddress;
    std::optional<Line> data, heldData;
    std::deque<Response> responseQueue;
    std::vector<bool> covered(FrameLines);
    std::array<unsigned, 17> retiredByStripe{}, fenceCycles{};
    unsigned retired = 0, issued = 0, yColumns = 0, yLast = 0, cycle = 0, nextFence = 0, successMask = 0;
    unsigned awStalls = 0, wStalls = 0, bStalls = 0, awFirst = 0, wFirst = 0, rasterStalls = 0;
    unsigned slotPeak = 0, ingressPeak = 0, linePeak = 0, creditPeak = 0, responsePeak = 0;
    unsigned reads = 0, readDelay = 0, workers = 0, doneHeld = 0;
    uint64_t readResponse = 0;
    bool readPending = false, responseOffered = false, failed = false, done = false;

    for (cycle = 1; cycle <= 14000000 && !done; ++cycle) {
        dut.mem_req_ready = !stalls || cycle % 13 < 11;
        dut.mem_rsp_valid = readPending && readDelay == 0;
        dut.mem_rsp_data = readResponse;
        dut.awready = !stalls || cycle % 37 < 12;
        dut.wready = !stalls || cycle % 29 < 11;
        const bool responseDue = !responseQueue.empty() && responseQueue.front().available <= cycle;
        if (responseDue && (!stalls || cycle % 257 < 31)) responseOffered = true;
        dut.bvalid = responseOffered;
        const bool finalError = responseOffered && injectError && retired == FrameLines - 1;
        dut.bresp = finalError ? 2 : 0;
        dut.done_ready = doneHeld >= 5;
        dut.eval();
        const bool errorNow = finalError && dut.bready;

        require(dut.stripes_fenced == (failed || errorNow ? 0 : successMask), "stripe fence did not match exact acknowledged coverage");
        require(!dut.surface_valid || (dut.done_valid && dut.done_status == 0 && retired == FrameLines &&
                                       successMask == 0x1ffff && !failed), "surface published before all fences and responses");

        if (heldAddress) require(dut.awvalid && dut.awaddr == *heldAddress, "AW changed under a stall");
        heldAddress.reset();
        if (dut.awvalid) {
            if (dut.awready) {
                require(!address, "two AW beats arrived without matching W");
                address = dut.awaddr;
                if (!data && !(dut.wvalid && dut.wready)) ++awFirst;
            } else {
                heldAddress = dut.awaddr;
                ++awStalls;
            }
        }
        Line writeData{};
        for (unsigned word = 0; word < writeData.size(); ++word) writeData[word] = dut.wdata[word];
        if (heldData) require(dut.wvalid && writeData == *heldData, "W changed under a stall");
        heldData.reset();
        if (dut.wvalid) {
            require(dut.wstrb == 0xffffffff, "surface write did not enable the full line");
            if (dut.wready) {
                require(!data, "two W beats arrived without matching AW");
                data = writeData;
                if (!address) ++wFirst;
            } else {
                heldData = writeData;
                ++wStalls;
            }
        }
        if (address && data) {
            require(*address >= SurfaceBase && *address % LineBytes == 0 && *address - SurfaceBase < BoxBytes,
                    "Bank 2B address escaped the aligned surface");
            const unsigned at = *address - SurfaceBase;
            const unsigned line = at / LineBytes;
            require(!covered[line], "Bank 2B line was written twice");
            for (unsigned byte = 0; byte < LineBytes; ++byte)
                if (uint8_t((*data)[byte / 4] >> (8 * (byte % 4))) != ref_surface(reference, at + byte)) {
                    std::cerr << "surface byte=" << at + byte << '\n';
                    throw std::runtime_error("physical-layout write differs from the NV12 oracle");
                }
            covered[line] = true;
            responseQueue.push_back({line, cycle + (stalls ? 3 + issued % 7 : 1)});
            ++issued;
            address.reset();
            data.reset();
        }
        responsePeak = std::max(responsePeak, unsigned(responseQueue.size()));
        if (responseDue && !responseOffered) ++bStalls;
        if (dut.bvalid && dut.bready) {
            require(responseDue, "B consumed without a completed ready write");
            const unsigned stripe = stripe_for_line(responseQueue.front().line);
            responseQueue.pop_front();
            responseOffered = false;
            ++retired;
            if (errorNow) failed = true;
            else {
                const unsigned stripeLines = stripe == 16 ? 5040 : 5760;
                require(++retiredByStripe[stripe] <= stripeLines, "stripe retired more lines than its extents");
                if (retiredByStripe[stripe] == stripeLines) {
                    require(stripe == nextFence, "complete stripes did not fence in raster order");
                    successMask |= 1u << stripe;
                    fenceCycles[nextFence++] = cycle + 1;
                }
            }
        }
        if (dut.y_fire) {
            const unsigned y = (yColumns / OutW) * 4;
            require(dut.y_offset == y * OutW + yColumns % OutW && dut.y_row == (y & 7), "writer luma column tag changed");
            ++yColumns;
            require(bool(dut.y_last) == (yColumns == OutY / 4), "writer input luma-end moved");
            yLast += dut.y_last;
        }
        rasterStalls += dut.y_raster_stall;
        slotPeak = std::max(slotPeak, unsigned(dut.adapter_slots));
        ingressPeak = std::max(ingressPeak, unsigned(dut.writer_ingress));
        linePeak = std::max(linePeak, unsigned(dut.writer_lines));
        creditPeak = std::max(creditPeak, unsigned(dut.writer_b_credits));

        if (dut.mem_rsp_valid && dut.mem_rsp_ready) readPending = false;
        else if (readPending && readDelay) --readDelay;
        if (dut.mem_req_valid && dut.mem_req_ready) {
            require(!readPending, "decoder exceeded outstanding read credit");
            const unsigned at = dut.mem_req_offset, bytes = dut.mem_req_bytes;
            require(bytes && bytes <= 8 && at + bytes <= packet.size(), "compressed read escaped the original packet");
            readResponse = 0;
            for (unsigned byte = 0; byte < bytes; ++byte) readResponse |= uint64_t(packet[at + byte]) << (8 * byte);
            readPending = true;
            readDelay = stalls ? reads % 3 : 0;
            ++reads;
            workers |= 1u << dut.mem_req_worker;
        }
        if (dut.done_valid) {
            require(!readPending && !address && !data && responseQueue.empty() && retired == FrameLines && issued == FrameLines,
                    "done reached before native input and Bank 2B writes drained");
            require(dut.published_base == SurfaceBase && dut.done_status == (injectError ? 0xf2 : 0) &&
                    bool(dut.surface_valid) == !injectError, "final Bank 2B status or base differs");
            ++doneHeld;
            done = dut.done_ready;
        }
        tick(dut);
    }

    require(done && workers == 15 && yColumns == OutY / 4 && yLast == 1 && nextFence == (injectError ? 16 : 17),
            "complete surface, luma write tags or fence coverage missed");
    require(slotPeak == 2 && ingressPeak <= 2 && linePeak <= 4 && creditPeak <= 8 && responsePeak <= 8,
            "Bank 2B buffering exceeded its bounds or both transpose groups were not exercised");
    if (stalls && !(awStalls && wStalls && bStalls && awFirst && wFirst && rasterStalls && creditPeak == 8)) {
        std::cerr << "AW stalls=" << awStalls << " W stalls=" << wStalls << " B stalls=" << bStalls
                  << " AW first=" << awFirst << " W first=" << wFirst << " Q8 stalls=" << rasterStalls
                  << " B credit peak=" << creditPeak << '\n';
        throw std::runtime_error("independent channel stalls or full B credits were not exercised");
    }

    std::cout << "PRORES_Q8_BANK2B_EXACT stalls=" << stalls << " final_b_error=" << injectError << " clocks=" << cycle - 1
              << " checked_surface_bytes=" << issued * LineBytes << " line_writes=" << issued << " responses=" << retired
              << " reads=" << reads << " worker_mask=" << workers << " y_columns=" << yColumns << " y_last=" << yLast
              << " fences=" << nextFence << " aw_stalls=" << awStalls << " w_stalls=" << wStalls << " b_stalls=" << bStalls
              << " aw_first=" << awFirst << " w_first=" << wFirst << " q8_backpressure=" << rasterStalls
              << " adapter_peak=" << slotPeak << " writer_ingress_peak=" << ingressPeak << " writer_lines_peak=" << linePeak
              << " b_credit_peak=" << creditPeak << " b_queue_peak=" << responsePeak << " done_held=" << doneHeld
              << " final_status=" << (injectError ? 0xf2 : 0) << " published=" << !injectError;
    for (unsigned stripe = 0; stripe < fenceCycles.size(); ++stripe) std::cout << " fence" << stripe << '=' << fenceCycles[stripe];
    std::cout << '\n';
}

int main(int argc, char** argv) try {
    require(argc == 3, "pass original ProRes packet and the fixed-point oracle");
    std::ifstream packetFile(argv[1], std::ios::binary), oracle(argv[2], std::ios::binary);
    require(packetFile.good() && oracle.good(), "could not open native inputs");
    const std::vector<uint8_t> packet((std::istreambuf_iterator<char>(packetFile)), {});
    const std::vector<uint8_t> reference((std::istreambuf_iterator<char>(oracle)), {});
    require(reference.size() == InY + BoxBytes + OutY, "incorrect fixed-point oracle extent");
    Vprores_q8_bank2b_replay dut;
    run(dut, packet, reference, false, false);
    run(dut, packet, reference, true, false);
    run(dut, packet, reference, true, true);
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
