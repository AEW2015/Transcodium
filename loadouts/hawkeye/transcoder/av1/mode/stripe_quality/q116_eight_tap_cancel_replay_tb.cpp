#include "Vq116_eight_tap_cancel_replay.h"

#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <iterator>
#include <optional>
#include <stdexcept>
#include <vector>

static constexpr unsigned InY = 3840 * 2160, OutY = 1920 * 1080, FrameBytes = 3 * OutY / 2;
static constexpr uint64_t Base = 0x1c0020000ULL;

static void require(bool ok, const char* text) {
    if (!ok) throw std::runtime_error(text);
}

static void tick(Vq116_eight_tap_cancel_replay& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

// mode 0 is an intact picture, mode 1 fails selected header traffic, and mode 2
// fails a later pending read while an already offered column is blocked.
static void run(Vq116_eight_tap_cancel_replay& dut, const std::vector<uint8_t>& packet,
                const std::vector<uint8_t>& reference, unsigned mode) {
    dut.allow_column = 1;
    dut.frame_bytes = packet.size();
    dut.eval();
    require(dut.start_ready, "the decoder/writer did not rearm without reset");
    dut.start_valid = 1;
    tick(dut);
    dut.start_valid = 0;

    std::vector<bool> present(FrameBytes / 32);
    std::deque<unsigned> acknowledgments;
    std::optional<std::array<unsigned, 4>> held;
    bool pending = false, faultResponse = false, armed = false, sawError = false;
    unsigned reads = 0, posted = 0, retired = 0, accepted = 0, cycle = 0, gateUntil = 0, bGateUntil = 0, readyAt = 0;
    unsigned maskedAbortClocks = 0, abortPendingClocks = 0, decoderDone = 0, doneStatus = 0;
    uint64_t response = 0;
    for (cycle = 1; cycle < 8000000; ++cycle) {
        dut.allow_column = cycle > gateUntil;
        dut.mem_req_ready = cycle % 13 < 11;
        dut.mem_rsp_valid = pending && cycle >= readyAt;
        dut.mem_rsp_data = response;
        dut.mem_rsp_error = dut.mem_rsp_valid && faultResponse;
        dut.awready = cycle % 7 < 4;
        dut.wready = dut.awready;
        dut.bvalid = !acknowledgments.empty() && acknowledgments.front() <= cycle && cycle > bGateUntil;
        dut.eval();
        const bool early = mode == 1 && reads == 1;
        const bool mid = mode == 2 && reads >= 90000 && posted > 1000 && dut.boundary_valid && !acknowledgments.empty();
        const bool inject = !armed && dut.mem_req_valid && dut.mem_req_ready && (early || mid);
        if (inject && mid) {
            gateUntil = cycle + 63;
            bGateUntil = cycle + 127;
            dut.allow_column = 0;
            dut.bvalid = 0;
            dut.eval();
        }

        const std::array<unsigned, 4> column{dut.boundary_offset, dut.boundary_count, dut.boundary_data, dut.boundary_row};
        if (held) require(dut.boundary_valid && column == *held, "abort altered a previously offered column");
        held.reset();
        if (dut.boundary_valid) {
            if (dut.boundary_ready) ++accepted;
            else held = column;
        }
        if (dut.aborting) {
            maskedAbortClocks += dut.boundary_valid && !dut.boundary_ready;
            abortPendingClocks += !acknowledgments.empty();
        }
        if (dut.decoded_valid) {
            require(dut.drained && !pending, "decode status arrived before filter/column/reader drain");
            if (!decoderDone) decoderDone = cycle;
        }

        if (dut.mem_rsp_valid && dut.mem_rsp_ready) {
            sawError |= faultResponse;
            pending = false;
        }
        if (dut.mem_req_valid && dut.mem_req_ready) {
            require(!pending, "native decoder exceeded its read credit");
            const unsigned at = dut.mem_req_offset, bytes = dut.mem_req_bytes;
            require(bytes && bytes <= 8 && at + bytes <= packet.size(), "compressed read escaped packet");
            response = 0;
            for (unsigned byte = 0; byte < bytes; ++byte) response |= uint64_t(packet[at + byte]) << (8 * byte);
            pending = true;
            readyAt = cycle + 1 + reads++ % 3;
            faultResponse = inject;
            armed |= inject;
        }

        const bool addressAccepted = dut.awvalid && dut.awready;
        require(addressAccepted == bool(dut.wvalid && dut.wready), "paired AXI test unexpectedly split AW and W");
        if (addressAccepted) {
            require(dut.awaddr >= Base && dut.awaddr % 32 == 0 && dut.awaddr - Base < FrameBytes &&
                    dut.wstrb == 0xffffffff, "bad Bank 2B byte address or strobe");
            const unsigned offset = dut.awaddr - Base;
            require(!present[offset / 32], "duplicate Bank 2B line on an aborted or clean frame");
            for (unsigned lane = 0; lane < 32; ++lane) {
                const unsigned at = offset + lane;
                const unsigned referenceOffset = at < OutY ? InY + FrameBytes + at : InY + at;
                require(uint8_t(dut.wdata[lane / 4] >> (8 * (lane % 4))) == reference[referenceOffset],
                        "staged production surface data differs from the Q8 oracle");
            }
            present[offset / 32] = true;
            acknowledgments.push_back(cycle + 21);
            ++posted;
        }
        if (dut.bvalid && dut.bready) {
            require(!acknowledgments.empty(), "writer retired a nonexistent response");
            acknowledgments.pop_front();
            ++retired;
        }
        require(!dut.surface_valid || (mode == 0 && retired == FrameBytes / 32 && dut.stripes_fenced == 0x1ffff),
                "the incomplete/aborted surface was published");
        if (dut.done_valid) {
            require(decoderDone && !pending && acknowledgments.empty() && retired == posted, "writer reported before draining");
            doneStatus = dut.done_status;
            if (mode == 0) require(dut.surface_valid && doneStatus == 0 && posted == FrameBytes / 32,
                                   "clean frame did not publish the complete surface");
            else require(sawError && doneStatus != 0 && !dut.surface_valid && dut.stripes_fenced == 0,
                         "failed compressed read left a published surface or fence");
            tick(dut);
            break;
        }
        tick(dut);
    }
    require(cycle < 8000000, "native cancellation replay timed out");
    if (mode == 1) require(accepted == 0 && posted == 0, "the early read failure offered a pixel");
    std::cout << "Q116_EIGHT_TAP_CANCEL_EXACT mode=" << mode << " clocks=" << cycle << " reads=" << reads
              << " offered=" << accepted << " lines=" << posted << " retired=" << retired
              << " abort_column_stall=" << maskedAbortClocks << " abort_pending_b=" << abortPendingClocks
              << " decoder_done=" << decoderDone << " status=" << doneStatus << '\n';
    if (mode == 2 && !(posted > 1000 && posted < FrameBytes / 32 && maskedAbortClocks && abortPendingClocks)) {
        std::cerr << "mid-picture posted=" << posted << " held during abort=" << maskedAbortClocks
                  << " B pending during abort=" << abortPendingClocks << '\n';
        throw std::runtime_error("mid-picture fault did not exercise a stalled column and pending writes");
    }
}

int main(int argc, char** argv) try {
    require(argc == 3, "pass the original packet and the exact fixed-point reference");
    std::ifstream packetFile(argv[1], std::ios::binary), refFile(argv[2], std::ios::binary);
    const std::vector<uint8_t> packet((std::istreambuf_iterator<char>(packetFile)), {});
    const std::vector<uint8_t> reference((std::istreambuf_iterator<char>(refFile)), {});
    require(!packet.empty() && reference.size() == InY + FrameBytes + OutY, "incorrect source fixture extent");
    Vq116_eight_tap_cancel_replay dut;
    dut.clk = 0;
    dut.rst = 1;
    dut.start_valid = 0;
    dut.done_ready = 1;
    dut.mem_req_ready = 0;
    dut.mem_rsp_valid = 0;
    dut.awready = 0;
    dut.wready = 0;
    dut.bvalid = 0;
    tick(dut);
    dut.rst = 0;
    for (unsigned mode : {1, 0, 2, 0}) run(dut, packet, reference, mode);
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
