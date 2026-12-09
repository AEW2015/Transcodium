#include "Vavc_annexb_marker_index.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <vector>

namespace {
using Bytes = std::vector<uint8_t>;
using ChunkWidths = std::vector<unsigned>;

struct Word {
    uint32_t offset, markers, long_markers;
    unsigned count;
    bool last;
};

void require(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}

void tick(Vavc_annexb_marker_index &dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void reset(Vavc_annexb_marker_index &dut) {
    dut.reset = 1;
    dut.input_valid = dut.output_ready = 0;
    tick(dut);
    dut.reset = 0;
    dut.eval();
    require(!dut.output_valid, "marker stage survived reset");
}

void run(Vavc_annexb_marker_index &dut, const char *name, const std::vector<Bytes> &frames,
         const ChunkWidths &widths, bool stalled) {
    std::deque<Word> expected;
    size_t frame = 0, offset = 0, accepted = 0, retired = 0;
    unsigned markers = 0, long_markers = 0, zero_run = 0, held = 0, peak = 0;
    size_t total_bytes = 0;
    for (const auto &bytes : frames) total_bytes += bytes.size();
    reset(dut);
    for (size_t clocks = 0; clocks < 3 * total_bytes + 64; ++clocks) {
        dut.input_valid = frame < frames.size();
        unsigned count = 0;
        if (dut.input_valid) {
            count = std::min(size_t(widths[accepted % widths.size()]), frames[frame].size() - offset);
            dut.input_count = count;
            dut.input_last = offset + count == frames[frame].size();
            for (unsigned word = 0; word < 8; ++word) dut.input_data[word] = 0;
            for (unsigned i = 0; i < count; ++i)
                dut.input_data[i / 4] |= uint32_t(frames[frame][offset + i]) << (8 * (i % 4));
        }
        dut.output_ready = !stalled || clocks % 19 >= 5;
        dut.eval();

        if (dut.output_valid) {
            require(!expected.empty(), "spurious output word");
            const auto &word = expected.front();
            require(dut.output_offset == word.offset && dut.output_count == word.count &&
                    bool(dut.output_last) == word.last && dut.output_prefix == word.markers &&
                    dut.output_prefix4 == word.long_markers, "marker, count or byte offset differs from scalar reference");
            if (dut.output_ready) {
                expected.pop_front();
                ++retired;
            } else {
                ++held;
            }
        }
        if (dut.input_valid && dut.input_ready) {
            Word word{uint32_t(offset), 0, 0, count, bool(dut.input_last)};
            for (unsigned i = 0; i < count; ++i) {
                const auto byte = frames[frame][offset + i];
                if (byte == 1 && zero_run >= 2) {
                    word.markers |= uint32_t(1) << i;
                    ++markers;
                    if (zero_run >= 3) {
                        word.long_markers |= uint32_t(1) << i;
                        ++long_markers;
                    }
                }
                zero_run = byte == 0 ? std::min(3u, zero_run + 1) : 0;
            }
            expected.push_back(word);
            peak = std::max(peak, unsigned(expected.size()));
            ++accepted;
            if (word.last) {
                offset = 0;
                zero_run = 0;
                ++frame;
            } else {
                offset += count;
            }
        }
        tick(dut);
        if (frame == frames.size() && expected.empty()) {
            require(accepted == retired && peak <= 2 && (!stalled || held != 0), "unexpected pipeline occupancy");
            std::cout << name << ' ' << total_bytes << ' ' << accepted << ' ' << markers << ' ' << long_markers << ' '
                      << clocks + 1 << ' ' << peak << ' ' << held << '\n';
            return;
        }
    }
    throw std::runtime_error("marker index did not drain");
}
}

int main(int argc, char **argv) try {
    require(argc == 2, "usage: marker_index ORIGINAL_AU0.h264");
    std::ifstream input(argv[1], std::ios::binary);
    Bytes raw{std::istreambuf_iterator<char>(input), std::istreambuf_iterator<char>()};
    require(raw.size() == 2227972, "expected byte-exact original Sony AU0");
    Vavc_annexb_marker_index dut;
    run(dut, "original-ready", {raw}, {32}, false);
    run(dut, "original-stalled", {raw}, {1, 2, 31, 32, 3, 17, 4, 32}, true);
    Bytes edges(160, 0xff);
    // Short and long prefixes split at word boundaries, an escaped 01,
    // and a zero run followed by a new frame beginning with a lone 01.
    for (auto index : std::array<unsigned, 10>{29, 30, 31, 61, 62, 63, 93, 94, 126, 127})
        edges[index] = 0;
    for (auto index : std::array<unsigned, 4>{32, 64, 96, 128}) edges[index] = 1;
    edges[95] = 3;
    edges[158] = edges[159] = 0;
    run(dut, "boundary-stalled", {edges, {1, 0, 0, 1, 0, 0, 0, 1}, {}}, {32}, true);
    return 0;
} catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
}
