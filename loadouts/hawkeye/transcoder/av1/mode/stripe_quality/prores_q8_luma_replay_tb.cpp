#include "Vprores_q8_luma_replay.h"

#include <algorithm>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <optional>
#include <stdexcept>
#include <vector>

static constexpr unsigned InY = 3840 * 2160, OutW = 1920, OutY = OutW * 1080;
static constexpr unsigned BoxBytes = 3 * OutY / 2;

static void require(bool ok, const char* text) {
    if (!ok) throw std::runtime_error(text);
}

static void tick(Vprores_q8_luma_replay& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

struct Word {
    uint64_t data;
    unsigned tag;
    unsigned count;
    bool operator==(const Word& other) const {
        return data == other.data && tag == other.tag && count == other.count;
    }
};

static void held(std::optional<Word>& previous, bool valid, bool ready, Word word) {
    if (previous) require(valid && *previous == word, "blocked port changed a pending word or marker");
    if (valid && !ready) previous = word;
    else previous.reset();
}

static void replay(Vprores_q8_luma_replay& dut, const std::vector<uint8_t>& packet,
                   const std::vector<uint8_t>& expected, bool useQ8, bool stalls) {
    dut.clk = 0;
    dut.rst = 1;
    dut.use_q8 = useQ8;
    dut.start_valid = 0;
    dut.mem_req_ready = 0;
    dut.mem_rsp_valid = 0;
    dut.mem_rsp_error = 0;
    dut.box_ready = 0;
    dut.scaled_ready = 0;
    dut.done_ready = 1;
    tick(dut);
    dut.rst = 0;
    dut.eval();
    require(dut.start_ready && !dut.done_valid && !dut.box_valid && !dut.scaled_valid, "replay reset leaked state");
    dut.frame_bytes = packet.size();
    dut.start_valid = 1;
    tick(dut);
    dut.start_valid = 0;

    std::vector<bool> boxSeen(BoxBytes);
    std::optional<Word> blockedBox, blockedRaster, blockedScale;
    unsigned boxY = 0, boxUV = 0, filteredY = 0, rasterY = 0, firstY = 0, lastY = 0, lastRaster = 0;
    unsigned firstMarkers = 0, lastMarkers = 0, rasterMarkers = 0, cycle = 0, reads = 0, delay = 0, workers = 0;
    unsigned normStalls = 0, rasterStalls = 0, q8Stalls = 0, boxStalls = 0;
    unsigned normPeak = 0, transposePeak = 0, readPeak = 0, lookaheadPeak = 0, rowReadPeak = 0, hPeak = 0, vPeak = 0;
    uint64_t response = 0;
    bool pending = false, done = false, preferQ8 = false;

    for (cycle = 1; cycle <= 12000000 && !done; ++cycle) {
        dut.mem_req_ready = !stalls || cycle % 13 < 11;
        dut.mem_rsp_valid = pending && delay == 0;
        dut.mem_rsp_data = response;
        dut.eval();
        const bool sinkReady = !stalls || cycle % 29 < 18;
        // Both alternatives receive one output-word service credit per cycle.
        // When split luma and chroma both need it, alternate service on retirement.
        const bool grantQ8 = dut.scaled_valid && (!dut.box_valid || preferQ8);
        dut.box_ready = sinkReady && !grantQ8;
        dut.scaled_ready = sinkReady && grantQ8;
        dut.eval();

        held(blockedBox, dut.box_valid, dut.box_ready, {dut.box_data, dut.box_offset, dut.box_count});
        held(blockedRaster, dut.raster_valid, dut.raster_ready, {dut.raster_pixels, dut.raster_last, 8});
        held(blockedScale, dut.scaled_valid, dut.scaled_ready,
             {dut.scaled_data, unsigned(dut.scaled_first) | (unsigned(dut.scaled_last) << 1), 4});

        if (dut.box_valid && dut.box_ready) {
            require(dut.box_count == 2 || dut.box_count == 4, "invalid box write size");
            if (dut.box_offset < OutY) {
                require(!useQ8 && dut.box_count == 4, "unexpected box output on the Q8 luma path");
                if (!firstY) firstY = cycle;
                lastY = cycle;
                boxY += dut.box_count;
            } else boxUV += dut.box_count;
            for (unsigned row = 0; row < dut.box_count; ++row) {
                const unsigned address = dut.box_offset + row * OutW;
                require(address < BoxBytes && !boxSeen[address], "duplicate or out-of-range box write");
                require(uint8_t(dut.box_data >> (8 * row)) == expected[InY + address], "box path differs from stock oracle");
                boxSeen[address] = true;
            }
            preferQ8 = true;
        }
        if (dut.raster_valid && dut.raster_ready) {
            require(useQ8 && rasterY + 8 <= InY, "unexpected transposed raster word");
            for (unsigned lane = 0; lane < 8; ++lane)
                require(uint8_t(dut.raster_pixels >> (8 * lane)) == expected[rasterY + lane], "normalized raster differs from stock");
            rasterY += 8;
            require(bool(dut.raster_last) == (rasterY == InY), "normalized frame-end moved");
            if (dut.raster_last) lastRaster = cycle;
            rasterMarkers += dut.raster_last;
        }
        if (dut.scaled_valid && dut.scaled_ready) {
            require(useQ8 && filteredY + 4 <= OutY, "unexpected Q8 raster word");
            require(bool(dut.scaled_first) == (filteredY == 0), "Q8 frame-start moved");
            for (unsigned lane = 0; lane < 4; ++lane) {
                const uint8_t actual = dut.scaled_data >> (8 * lane);
                if (actual != expected[InY + BoxBytes + filteredY + lane]) {
                    std::cerr << "Q8 y=" << (filteredY + lane) / OutW << " x=" << (filteredY + lane) % OutW << '\n';
                    throw std::runtime_error("Q8 luma differs from the fixed-point host oracle");
                }
            }
            filteredY += 4;
            require(bool(dut.scaled_last) == (filteredY == OutY), "Q8 frame-end moved");
            if (!firstY) firstY = cycle;
            lastY = cycle;
            firstMarkers += dut.scaled_first;
            lastMarkers += dut.scaled_last;
            preferQ8 = false;
        }

        normStalls += dut.norm_stall;
        boxStalls += dut.box_valid && !dut.box_ready;
        q8Stalls += dut.scaled_valid && !dut.scaled_ready;
        rasterStalls += dut.raster_valid && !dut.raster_ready;
        normPeak = std::max(normPeak, unsigned(dut.norm_occupied));
        transposePeak = std::max(transposePeak, unsigned(dut.transpose_occupied));
        readPeak = std::max(readPeak, unsigned(dut.transpose_pending));
        lookaheadPeak = std::max(lookaheadPeak, unsigned(dut.held_horizontal));
        rowReadPeak = std::max(rowReadPeak, unsigned(dut.held_vertical));
        hPeak = std::max(hPeak, unsigned(dut.horizontal_occupied));
        vPeak = std::max(vPeak, unsigned(dut.vertical_occupied));

        if (dut.mem_rsp_valid && dut.mem_rsp_ready) pending = false;
        else if (pending && delay) --delay;
        if (dut.mem_req_valid && dut.mem_req_ready) {
            require(!pending, "decoder exceeded its outstanding read credit");
            const unsigned address = dut.mem_req_offset, bytes = dut.mem_req_bytes;
            require(bytes && bytes <= 8 && address + bytes <= packet.size(), "read escaped the original access unit");
            response = 0;
            for (unsigned byte = 0; byte < bytes; ++byte) response |= uint64_t(packet[address + byte]) << (8 * byte);
            pending = true;
            delay = stalls ? reads % 3 : 0;
            ++reads;
            workers |= 1u << dut.mem_req_worker;
        }
        done = dut.done_valid;
        if (done) require(dut.done_status == 0 && !pending && !dut.box_valid && !dut.scaled_valid,
                          "frame fence committed before successful decoder and scaler drain");
        tick(dut);
    }

    require(done && workers == 15 && boxUV == OutY / 2 && boxY + filteredY == OutY && firstY && lastY,
            "complete native picture, four-worker or output coverage missed");
    if (useQ8) {
        require(rasterY == InY && firstMarkers == 1 && lastMarkers == 1 && rasterMarkers == 1 && lastRaster,
                "Q8 framing or complete source raster coverage missed");
        require(transposePeak == 2 && readPeak == 1 && hPeak > 0 && hPeak <= 5 && vPeak > 0 && vPeak <= 5,
                "Q8 buffer occupancy coverage missed");
        if (stalls) require(normStalls && boxStalls && rasterStalls && q8Stalls, "joined Q8 stall coverage missed");
    }
    std::cout << "PRORES_Q8_LUMA_FRAME_EXACT q8=" << useQ8 << " stalled=" << stalls << " clocks=" << cycle - 1
              << " reads=" << reads << " worker_mask=" << workers << " luma=" << boxY + filteredY << " chroma=" << boxUV
              << " raster=" << rasterY << " first_luma=" << firstY << " last_luma=" << lastY << " last_raster=" << lastRaster
              << " first_markers=" << firstMarkers << " last_markers=" << lastMarkers << " raster_markers=" << rasterMarkers
              << " norm_stalls=" << normStalls << " box_stalls=" << boxStalls << " raster_stalls=" << rasterStalls
              << " q8_stalls=" << q8Stalls << " norm_peak=" << normPeak << " transpose_peak=" << transposePeak
              << " transpose_read_peak=" << readPeak << " horizontal_lookahead_peak=" << lookaheadPeak
              << " row_read_peak=" << rowReadPeak << " horizontal_pipe_peak=" << hPeak << " vertical_pipe_peak=" << vPeak << '\n';
}

int main(int argc, char** argv) try {
    require(argc == 3, "pass the unchanged ProRes packet and the fixed-point host reference");
    std::ifstream compressed(argv[1], std::ios::binary), oracle(argv[2], std::ios::binary);
    require(compressed.good() && oracle.good(), "could not open native inputs");
    const std::vector<uint8_t> packet((std::istreambuf_iterator<char>(compressed)), {});
    const std::vector<uint8_t> expected((std::istreambuf_iterator<char>(oracle)), {});
    require(expected.size() == InY + BoxBytes + OutY, "incorrect fixed-point oracle extent");
    Vprores_q8_luma_replay dut;
    for (bool stalls : {false, true})
        for (bool useQ8 : {false, true}) replay(dut, packet, expected, useQ8, stalls);
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
