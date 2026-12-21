#include "Vavc_uhd_i420_slice_pipeline.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <vector>

namespace {
using Pipeline = Vavc_uhd_i420_slice_pipeline;
using Image = std::vector<uint8_t>;
using Beat = std::array<uint32_t, 8>;
constexpr unsigned width = 3840, h = 2160, y_bytes = width * h, frame_bytes = y_bytes * 3 / 2;
constexpr unsigned mb_columns = width / 16, surface_writes = frame_bytes / 32, scaled_bytes = frame_bytes / 4;
constexpr std::array<unsigned, 8> first{0, 16, 33, 50, 67, 84, 101, 118}, rows{16, 17, 17, 17, 17, 17, 17, 17};
constexpr std::array<unsigned, 3> display_order{1, 2, 0};

void require(bool valid, const char *message) {
    if (!valid) throw std::runtime_error(message);
}

void tick(Pipeline &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

struct Original {
    unsigned au, index, slot, duration;
    int64_t pts, dts;
    Image frame = Image(frame_bytes);
};

void descriptor(Pipeline &dut, const Original &picture) {
    dut.surface_index = picture.index;
    dut.surface_decode_au = picture.au;
    dut.surface_slot = picture.slot;
    dut.surface_pts = picture.pts;
    dut.surface_dts = picture.dts;
    dut.surface_duration = picture.duration;
}

void chunk(Pipeline &dut, const Image &frame, unsigned lane, unsigned ordinal) {
    const unsigned kind = ordinal % 12, mb = ordinal / 12;
    const unsigned plane = kind < 4 ? 0 : (kind - 4) / 4 + 1;
    const unsigned side = plane ? 4 : 8, stride = plane ? width / 2 : width;
    const unsigned x = (mb % mb_columns * 2 + kind % 2) * side;
    const unsigned y = (first[lane] * 2 + mb / mb_columns * 2 + kind / 2 % 2) * side;
    const unsigned base = plane ? y_bytes + (plane - 1) * y_bytes / 4 : 0;
    dut.chunk_index |= kind << (4 * lane);
    if (kind == 11) dut.chunk_last |= 1U << lane;
    for (unsigned word = 0; word < 16; ++word) dut.chunk_pixels[16 * lane + word] = 0;
    for (unsigned row = 0; row < side; ++row)
        for (unsigned col = 0; col < side; ++col) {
            const unsigned offset = row * side + col;
            const auto value = frame[base + (y + row) * stride + x + col];
            dut.chunk_pixels[lane * 16 + offset / 4] |= uint32_t(value) << (8 * (offset % 4));
        }
}

struct Memory {
    struct Address { unsigned au, offset, lane; };
    struct Burst { unsigned au, offset, beat, due; };
    std::array<Image, 3> data{Image(frame_bytes), Image(frame_bytes), Image(frame_bytes)};
    std::array<std::vector<bool>, 3> seen{std::vector<bool>(surface_writes), std::vector<bool>(surface_writes),
                                          std::vector<bool>(surface_writes)};
    std::array<std::deque<unsigned>, 8> replies;
    std::array<unsigned, 3> written{}, reads{}, accepted_b{};
    std::optional<Address> aw;
    std::optional<Beat> w;
    std::deque<Burst> ar;
    bool returning = false, injected = false;
    unsigned b_cursor = 0, overlap = 0, peak_ar = 0;

    void drive(Pipeline &dut, unsigned cycle, unsigned writing, bool fault) {
        dut.awready = !aw && cycle % 7 < 5;
        dut.arready = ar.size() < 4 && cycle % 17 >= 3;
        returning |= !ar.empty() && ar.front().due <= cycle && cycle % 2 == 1 && cycle % 19 >= 3;
        dut.wready = !w && !returning && cycle % 13 >= 2;
        dut.rvalid = returning;
        dut.rresp = 0;
        dut.rid = 2;
        if (returning) {
            const auto &request = ar.front();
            const auto offset = request.offset + 32 * request.beat;
            require(seen[request.au][offset / 32], "scaler accessed an unwritten DDR beat");
            for (unsigned word = 0; word < 8; ++word) {
                dut.rdata[word] = 0;
                for (unsigned byte = 0; byte < 4; ++byte)
                    dut.rdata[word] |= uint32_t(data[request.au][offset + 4 * word + byte]) << (8 * byte);
            }
            dut.rlast = request.beat == 7;
        }
        dut.bvalid = 0;
        for (unsigned offset = 0; offset < 8; ++offset) {
            const unsigned lane = (b_cursor + offset) % 8;
            if (replies[lane].empty() || replies[lane].front() > cycle) continue;
            dut.bvalid = 1;
            dut.bid = lane;
            dut.bresp = fault && writing == 2 && lane == 3 && !injected ? 2 : 0;
            break;
        }
    }

    void sample(Pipeline &dut, const Original &displayed, const Original &writing, unsigned cycle, bool fault) {
        if (dut.rvalid && dut.rready) {
            returning = false;
            if (++ar.front().beat == 8) ar.pop_front();
        }
        if (dut.arvalid && dut.arready) {
            const auto au = displayed.au;
            const unsigned offset = 256 * reads[au];
            require(!(fault && au == 2) && written[au] == surface_writes && accepted_b[au] == written[au] &&
                    dut.araddr == (uint64_t{displayed.slot} << 24) + offset && offset + 256 <= frame_bytes && dut.arlen == 7,
                    "a read crossed a write fence, failed picture, or ordered surface");
            ar.push_back({au, offset, 0, cycle + 9 + cycle % 7});
            ++reads[au];
            peak_ar = std::max(peak_ar, unsigned(ar.size()));
        }
        if (dut.bvalid) {
            require(dut.bready, "a pending write response lost its owner");
            const unsigned lane = dut.bid;
            injected |= dut.bresp != 0;
            replies[lane].pop_front();
            ++accepted_b[writing.au];
            b_cursor = (lane + 1) % 8;
        }
        if (dut.awvalid && dut.awready) {
            const auto base = uint64_t{writing.slot} << 24;
            require(dut.awaddr >= base && dut.awaddr - base + 32 <= frame_bytes && dut.awaddr % 32 == 0 && dut.awid < 8,
                    "a write escaped its live surface");
            aw = Address{writing.au, unsigned(dut.awaddr - base), dut.awid};
        }
        if (dut.wvalid && dut.wready) {
            require(dut.wstrb == UINT32_MAX, "a write omitted I420 samples");
            w.emplace();
            for (unsigned word = 0; word < 8; ++word) (*w)[word] = dut.wdata[word];
        }
        if (!aw || !w) return;
        const auto [au, offset, lane] = *aw;
        require(au == writing.au && !seen[au][offset / 32], "a write repeated or crossed its owner");
        for (unsigned byte = 0; byte < 32; ++byte) {
            const auto value = uint8_t((*w)[byte / 4] >> (8 * (byte % 4)));
            require(value == writing.frame[offset + byte], "slice writer changed an original reconstructed sample");
            data[au][offset + byte] = value;
        }
        seen[au][offset / 32] = true;
        ++written[au];
        if (!ar.empty()) ++overlap;
        replies[lane].push_back(cycle + 7 + (cycle + 11 * lane) % 26);
        aw.reset();
        w.reset();
    }
};

void replay(Pipeline &dut, const std::array<Original, 3> &pictures, bool fault, char **paths) {
    dut.init_valid = 1;
    dut.init_index = 0;
    dut.eval();
    require(dut.init_ready, "a previous attempt kept a retired slot live");
    tick(dut);
    dut.init_valid = 0;
    descriptor(dut, pictures[0]);
    dut.surface_index = 8;
    dut.start_valid = 1;
    dut.eval();
    require(!dut.start_ready, "an out-of-window surface could block earlier ranks at the writer fence");
    tick(dut);
    dut.start_valid = 0;

    Memory memory;
    std::array<Image, 3> output;
    std::array<unsigned, 8> issued{};
    std::array<unsigned, 3> retired{};
    unsigned accepted = 0, displayed = 0, writing = 0, chunks_held = 0;
    bool alias_offered = false;
    for (unsigned cycle = 0; cycle < 14000000; ++cycle) {
        const auto &show = pictures[display_order[displayed]];
        const auto &now = pictures[writing];
        memory.drive(dut, cycle, writing, fault);
        const bool try_alias = accepted == 1 && !alias_offered;
        dut.start_valid = accepted < 3;
        if (dut.start_valid) descriptor(dut, pictures[try_alias ? 0 : accepted]);
        dut.chunk_index = dut.chunk_last = dut.chunk_valid = 0;
        if (accepted != 0) {
            for (unsigned lane = 0; lane < 8; ++lane) {
                const auto mask = 1U << lane;
                if (issued[lane] >= rows[lane] * mb_columns * 12 ||
                    (!(chunks_held & mask) && (cycle + lane * 3) % 11 < 2)) continue;
                dut.chunk_valid |= mask;
                chunk(dut, now.frame, lane, issued[lane]);
            }
        }
        dut.scaled_ready = cycle % 11 >= 3;
        dut.done_ready = cycle % 13 < 3;
        dut.eval();
        require(!dut.protocol_fault && !dut.rejected, "a valid native surface lost its lease or write response");
        if (try_alias) {
            require(!dut.start_ready, "an existing display lease allowed its DDR slot to be overwritten");
            if (memory.accepted_b[0] == surface_writes) {
                dut.surface_slot = pictures[1].slot;
                dut.eval();
                alias_offered = dut.start_ready;
                dut.surface_slot = pictures[0].slot;
                dut.eval();
            }
        }
        const bool start = dut.start_valid && dut.start_ready;
        memory.sample(dut, show, now, cycle, fault);
        for (unsigned lane = 0; lane < 8; ++lane)
            if (dut.chunk_valid & dut.chunk_ready & (1U << lane)) ++issued[lane];
        chunks_held = dut.chunk_valid & ~dut.chunk_ready;
        if (start) {
            writing = accepted++;
            issued.fill(0);
            chunks_held = 0;
        }

        if (dut.scaled_valid || dut.done_valid)
            require(dut.presentation_index == displayed && dut.decode_au == show.au && dut.leased_slot == show.slot &&
                    int64_t(dut.pts) == show.pts && int64_t(dut.dts) == show.dts && dut.duration == show.duration,
                    "a live write fence changed the original presentation descriptor");
        if (dut.scaled_valid && dut.scaled_ready) {
            auto &scaled = output[displayed];
            require(!(fault && show.au == 2) && scaled.size() + 2 <= scaled_bytes &&
                    dut.scaled_last == (scaled.size() + 2 == scaled_bytes), "scaled data crossed a picture boundary");
            scaled.push_back(uint8_t(dut.scaled_pixels));
            scaled.push_back(uint8_t(dut.scaled_pixels >> 8));
        }
        if (dut.done_valid && dut.done_ready) {
            const bool failed = fault && show.au == 2;
            require(dut.done_error == failed && memory.ar.empty() &&
                    memory.reads[show.au] == (failed ? 0 : frame_bytes / 256) &&
                    output[displayed].size() == (failed ? 0 : scaled_bytes), "a display retirement escaped its fence");
            retired[displayed++] = cycle + 1;
        }
        tick(dut);
        if (displayed < 3) continue;
        dut.eval();
        require(alias_offered && memory.injected == fault && memory.overlap > 0 && memory.peak_ar == 4 && dut.init_ready,
                "the model did not exercise overlap, lease protection, error drainage, and all read credits");
        for (unsigned au = 0; au < 3; ++au) {
            const bool failed = fault && au == 2;
            require(memory.written[au] == memory.accepted_b[au] &&
                    (failed ? memory.written[au] < surface_writes : memory.written[au] == surface_writes),
                    "a frame retired with incorrect Bank A write accounting");
        }
        for (unsigned i = 0; paths && i < 3; ++i) {
            std::ofstream file(paths[i], std::ios::binary);
            file.write(reinterpret_cast<const char *>(output[i].data()), output[i].size());
            require(bool(file), "could not retain a scaled raster");
        }
        std::cout << (fault ? "middle-bid-error" : "same-instance-retry") << ' ' << retired[0] << ' ' << retired[1] << ' '
                  << retired[2] << ' ' << memory.written[2] << ' ' << memory.overlap << ' ' << memory.peak_ar << '\n';
        return;
    }
    throw std::runtime_error("the joined native presentation replay exceeded its cycle budget");
}
}

int main(int argc, char **argv) try {
    require(argc == 8, "usage: i420_slice_pipeline_tb MANIFEST NATIVE_AU0 NATIVE_AU1 NATIVE_AU2 DISPLAY0 DISPLAY1 DISPLAY2");
    std::ifstream meta(argv[1]);
    std::array<Original, 3> pictures;
    for (unsigned i = 0; i < 3; ++i) {
        auto &picture = pictures[i];
        require(bool(meta >> picture.au >> picture.index >> picture.slot >> picture.pts >> picture.dts >> picture.duration) &&
                picture.au == i && picture.index < 3 && display_order[picture.index] == i, "incorrect original decode order");
        std::ifstream raster(argv[i + 2], std::ios::binary);
        require(bool(raster.read(reinterpret_cast<char *>(picture.frame.data()), frame_bytes)) && raster.peek() == EOF,
                "fixture did not provide a complete native UHD surface");
    }
    Pipeline dut;
    dut.reset = 1;
    dut.init_valid = dut.start_valid = dut.chunk_valid = dut.chunk_error = dut.bvalid = dut.rvalid = 0;
    dut.arready = dut.awready = dut.wready = dut.done_ready = dut.scaled_ready = 0;
    tick(dut);
    dut.reset = 0;
    replay(dut, pictures, true, nullptr);
    replay(dut, pictures, false, argv + 5);
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
