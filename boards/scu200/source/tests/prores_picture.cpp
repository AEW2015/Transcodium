#include "Vprores_packet_decode_split.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using Bytes = std::vector<uint8_t>;

Bytes read_file(const std::string& path) {
    std::ifstream file(path, std::ios::binary);
    if (!file)
        throw std::runtime_error("cannot open " + path);
    return Bytes(std::istreambuf_iterator<char>(file), {});
}

uint16_t be16(const Bytes& data, size_t index) {
    return (uint16_t(data.at(index)) << 8) | data.at(index + 1);
}

#ifdef PRORES_PARALLEL_SLICES
void store_be(Bytes& bytes, size_t offset, unsigned count, uint32_t value) {
    for (unsigned i = 0; i < count; ++i)
        bytes.at(offset + i) = value >> (8 * (count - 1 - i));
}

Bytes oversized_first_slice(Bytes packet, unsigned slices) {
    const size_t picture = 8 + be16(packet, 8);
    const size_t table = picture + (packet.at(picture) >> 3);
    const size_t first_header = table + 2*slices;
    const unsigned header_bytes = packet.at(first_header) >> 3;
    const unsigned original_bytes = be16(packet, table);
    const unsigned oversized_bytes = header_bytes + 8193;
    if (original_bytes >= oversized_bytes)
        throw std::runtime_error("fixture slice already exceeds worker payload capacity");
    const unsigned padding = oversized_bytes - original_bytes;
    packet.insert(packet.begin() + first_header + original_bytes, padding, 0);
    store_be(packet, 0, 4, packet.size());
    store_be(packet, picture + 1, 4, packet.size() - picture);
    store_be(packet, table, 2, oversized_bytes);
    if (header_bytes == 8)
        store_be(packet, first_header + 6, 2, be16(packet, first_header + 6) + padding);
    return packet;
}
#endif

struct Fixture {
    Bytes packet;
    Bytes raster;
    unsigned width, height, chroma_width, slices;
    size_t first_payload;

    Fixture(const std::string& prefix, unsigned w, unsigned h)
        : packet(read_file(prefix + ".icpf")),
          raster(read_file(prefix + ".yuv422p10le")),
          width(w), height(h), chroma_width((w + 1) / 2) {
        if (width == 0 || height == 0 ||
            raster.size() != 2 * size_t(width + 2*chroma_width) * height)
            throw std::runtime_error("fixture has unexpected raster size");
        const size_t picture = 8 + be16(packet, 8);
        const unsigned packet_header = packet.at(picture) >> 3;
        const unsigned slice_width = 1u << (packet.at(picture + 7) >> 4);
        const unsigned mb_width = (width + 15) / 16;
        unsigned slices_per_row = mb_width / slice_width;
        for (unsigned tail = mb_width % slice_width; tail != 0; tail &= tail-1)
            ++slices_per_row;
        slices = ((height + 15) / 16) * slices_per_row;
        const size_t first_header = picture + packet_header + 2*slices;
        first_payload = first_header + (packet.at(first_header) >> 3);
    }

    unsigned row_width(unsigned plane) const {
        return plane == 0 ? width : chroma_width;
    }

    size_t sample_address(unsigned plane, unsigned x, unsigned y) const {
        size_t base = 0;
        if (plane > 0)
            base = size_t(width) * height + size_t(plane - 1) * chroma_width * height;
        return base + size_t(y)*row_width(plane) + x;
    }
};

struct Row {
    unsigned plane, x, y, slice, keep;
    std::array<unsigned, 8> samples;

    bool operator==(const Row& rhs) const {
        return plane == rhs.plane && x == rhs.x && y == rhs.y &&
               slice == rhs.slice && keep == rhs.keep && samples == rhs.samples;
    }
};

Row read_row(const Vprores_packet_decode_split& dut) {
    Row row{dut.out_plane, dut.out_x, dut.out_y, dut.out_slice, dut.out_keep, {}};
    for (unsigned k = 0; k < 8; ++k) {
        const unsigned bit = k*10;
        const unsigned word = bit/32;
        const unsigned shift = bit%32;
        uint64_t window = dut.out_pixel[word];
        if (word < 2)
            window |= uint64_t(dut.out_pixel[word+1]) << 32;
        row.samples[k] = (window >> shift) & 1023;
    }
    return row;
}

void edge(Vprores_packet_decode_split& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

void run_case(Vprores_packet_decode_split& dut, const Fixture& expected, const Bytes& packet,
              const std::string& label, unsigned result, bool stalls) {
    uint64_t cycle = 0;
    uint64_t first_row = 0, last_row = 0, samples = 0, rows = 0;
    size_t sent = 0;
    unsigned frame_headers = 0, slice = 0, clipped_rows = 0;
    bool input_pending = false;
    std::optional<Row> held_row;
    std::vector<uint8_t> seen(expected.raster.size()/2);
    const uint64_t watchdog = 40ull * packet.size() + 8ull * expected.width * expected.height;

    while (cycle++ < watchdog) {
        dut.in_valid = sent < packet.size() && (input_pending || !stalls || cycle%23 != 5);
        dut.in_data = sent < packet.size() ? packet[sent] : 0;
        dut.in_last = sent + 1 == packet.size();
        dut.frame_ready = !stalls || cycle%13 > 2;
        dut.out_ready = !stalls || cycle%17 > 3;
        dut.status_ready = 0;
        dut.eval();
        if (dut.frame_valid && dut.frame_ready) {
            if (++frame_headers != 1 || dut.width != expected.width ||
                dut.height != expected.height || dut.slice_count != expected.slices)
                throw std::runtime_error("frame descriptor mismatch in " + label);
        }
        input_pending = dut.in_valid && !dut.in_ready;
        if (dut.in_valid && dut.in_ready)
            ++sent;
        if (held_row && (!dut.out_valid || !(read_row(dut) == *held_row)))
            throw std::runtime_error("output changed under backpressure");
        held_row.reset();
        if (dut.out_valid) {
            const Row row = read_row(dut);
            if (!dut.out_ready) {
                held_row = row;
            } else {
                if (frame_headers != 1 || row.plane > 2 || row.y >= expected.height ||
                    row.x >= expected.row_width(row.plane) || row.x%8 != 0 ||
                    row.slice >= expected.slices || row.slice < slice || row.slice > slice+1)
                    throw std::runtime_error("invalid output coordinates in " + label);
                const unsigned count = std::min(8u, expected.row_width(row.plane) - row.x);
                if (row.keep != (1u << count) - 1)
                    throw std::runtime_error("visible-lane mask mismatch in " + label);
                for (unsigned k = 0; k < count; ++k) {
                    const auto idx = expected.sample_address(row.plane, row.x+k, row.y);
                    const unsigned gold = expected.raster[2*idx] | (unsigned(expected.raster[2*idx+1]) << 8);
                    if (seen[idx]++ || row.samples[k] != gold) {
                        throw std::runtime_error(
                            label + " mismatch at plane " + std::to_string(row.plane) +
                            " x=" + std::to_string(row.x+k) + " y=" + std::to_string(row.y) +
                            " slice=" + std::to_string(row.slice) + " expected " + std::to_string(gold) +
                            " got " + std::to_string(row.samples[k]));
                    }
                }
                samples += count;
                ++rows;
                clipped_rows += count < 8;
                slice = row.slice;
                if (first_row == 0)
                    first_row = cycle;
                last_row = cycle;
            }
        }
        if (dut.status_valid) {
            if (dut.status != result || sent != packet.size())
                throw std::runtime_error(label + " returned status " + std::to_string(dut.status) +
                                         " after " + std::to_string(sent) + " bytes");
            if (result == 0 && (samples != seen.size() || slice+1 != expected.slices))
                throw std::runtime_error(label + " returned incomplete picture");
            if (result != 0 && label != "late-truncation" && samples != 0)
                throw std::runtime_error(label + " unexpected provisional samples");
            if (label == "late-truncation" && samples == 0)
                throw std::runtime_error("late truncation did not exercise provisional output");
            for (unsigned hold = 0; hold < 3; ++hold) {
                edge(dut);
                if (!dut.status_valid || dut.status != result || dut.in_ready || dut.out_valid)
                    throw std::runtime_error("held status changed in " + label);
            }
            dut.status_ready = 1;
            dut.eval();
            edge(dut);
            std::cout << "PRORES_PICTURE_CASE case=" << label << " status=" << result
                      << " bytes=" << sent << " slices=" << (rows ? slice + 1 : 0)
                      << " rows=" << rows << " short_rows=" << clipped_rows << " samples=" << samples
                      << " first_row=" << first_row << " last_row=" << last_row
                      << " clocks=" << cycle << " stalls=" << stalls << std::endl;
            return;
        }
        edge(dut);
    }
    throw std::runtime_error("picture timeout in " + label + " byte " + std::to_string(sent) +
                             " slice " + std::to_string(slice));
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 4 || argc > 5) {
        std::cerr << "Usage: Vprores_packet_decode_split <fixture-prefix> <width> <height> [negative|paced]\n";
        return 2;
    }
    try {
        const Fixture picture(argv[1], std::stoul(argv[2]), std::stoul(argv[3]));
        const std::string mode = argc == 5 ? argv[4] : "";
        Vprores_packet_decode_split dut;
        dut.clk = 0;
        dut.reset = 1;
        dut.eval();
        edge(dut);
        edge(dut);
        dut.reset = 0;
        run_case(dut, picture, picture.packet, "full", 0, mode != "paced");
        if (mode == "negative") {
            auto malformed = picture.packet;
            malformed[4] ^= 0x40;
            run_case(dut, picture, malformed, "signature", 1, true);
            malformed.assign(picture.packet.begin(), picture.packet.begin() + picture.first_payload + 5);
            run_case(dut, picture, malformed, "early-truncation", 6, true);
            malformed.assign(picture.packet.begin(), picture.packet.begin() + picture.packet.size()/2);
            run_case(dut, picture, malformed, "late-truncation", 6, true);
            malformed = picture.packet;
            std::fill_n(malformed.begin()+picture.first_payload, 5, uint8_t(0));
            run_case(dut, picture, malformed, "entropy-padding", 11, true);
#ifdef PRORES_PARALLEL_SLICES
            malformed = oversized_first_slice(picture.packet, picture.slices);
            run_case(dut, picture, malformed, "worker-capacity", 12, true);
#endif
            run_case(dut, picture, picture.packet, "recovery", 0, true);
        }
        dut.final();
        std::cout << "PRORES_FULL_PICTURE_PASS fixture=" << argv[1] << std::endl;
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
