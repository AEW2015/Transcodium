#include "Vavc_i_first_mb_entropy.h"

#include <algorithm>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
void require(bool pass, const std::string& message) {
    if (!pass) throw std::runtime_error(message);
}

unsigned nibble(char digit) {
    if (digit >= '0' && digit <= '9') return digit - '0';
    require(digit >= 'a' && digit <= 'f', "invalid hexadecimal digit");
    return 10 + digit - 'a';
}

std::vector<uint8_t> bytes(const std::string& hex) {
    require(hex.size() % 2 == 0, "partial hexadecimal byte");
    std::vector<uint8_t> result;
    result.reserve(hex.size() / 2);
    for (unsigned index = 0; index < hex.size(); index += 2)
        result.push_back((nibble(hex[index]) << 4) + nibble(hex[index + 1]));
    return result;
}

template <std::size_t Count>
void read_wide(const std::string& hex, VlWide<Count>& words) {
    require(hex.size() == 8 * Count, "invalid coefficient word count");
    for (unsigned index = 0; index < Count; ++index)
        words[index] = std::stoul(hex.substr(hex.size() - 8 * (index + 1), 8), nullptr, 16);
}

struct Boundary {
    unsigned bits, range, offset;
};

struct Block {
    unsigned coded;
    uint64_t significant;
    Boundary boundary;
    VlWide<32> levels;
};

struct Slice {
    unsigned au, address, slice_qp, cabac_start, prefix_size, initial_offset, block_count;
    unsigned type, transform_8x8, chroma_mode, delta_present, cbp_luma, cbp_chroma, qp_y;
    int delta;
    uint64_t modes;
    Boundary header, terminal;
    unsigned ending;
    std::vector<Block> blocks;
    std::vector<uint8_t> rbsp;
};

bool read(std::istream& input, Slice& slice) {
    std::string modes, source, levels;
    if (!(input >> slice.au)) return false;
    input >> slice.address >> slice.slice_qp >> slice.cabac_start >> slice.prefix_size >> slice.initial_offset
          >> slice.block_count >> slice.type >> slice.transform_8x8 >> slice.chroma_mode >> modes >> slice.delta_present
          >> slice.cbp_luma >> slice.cbp_chroma >> slice.delta >> slice.qp_y >> slice.header.bits >> slice.header.range
          >> slice.header.offset >> source;
    require(bool(input), "incomplete slice header vector");
    slice.modes = std::stoull(modes, nullptr, 16);
    slice.rbsp = bytes(source);
    slice.blocks.resize(slice.block_count);
    for (auto& block : slice.blocks) {
        input >> block.coded >> block.significant >> block.boundary.bits >> block.boundary.range
              >> block.boundary.offset >> levels;
        require(bool(input), "incomplete block vector");
        read_wide(levels, block.levels);
    }
    input >> slice.ending >> slice.terminal.bits >> slice.terminal.range >> slice.terminal.offset;
    require(bool(input), "incomplete terminate result");
    return true;
}

class Replay {
    Vavc_i_first_mb_entropy dut;

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

    void start(const Slice& slice) {
        require(dut.event_ready, "previous transaction is still active");
        require(slice.prefix_size <= 18 && slice.prefix_size <= slice.rbsp.size(), "invalid prefix size");
        for (unsigned word = 0; word < 5; ++word) dut.event_prefix[word] = 0;
        for (unsigned index = 0; index < slice.prefix_size; ++index) {
            const unsigned position = slice.prefix_size - index - 1;
            dut.event_prefix[position / 4] |= uint32_t(slice.rbsp[index]) << (8 * (position % 4));
        }
        dut.first_mb = slice.address;
        dut.slice_qpy = slice.slice_qp;
        dut.transform_8x8_allowed = 1;
        dut.event_prefix_bytes = slice.prefix_size;
        dut.event_cabac_start_byte = slice.cabac_start;
        dut.event_prefix_last = slice.prefix_size == slice.rbsp.size();
        dut.event_valid = 1;
        dut.eval();
        tick();
        dut.event_valid = 0;
    }

    bool at_boundary(const Boundary& expected) const {
        return dut.bits_read == expected.bits && dut.cod_range == expected.range &&
               dut.cod_offset == expected.offset;
    }

public:
    Replay() {
        dut.clk = 0;
        dut.rst = 1;
        dut.event_valid = dut.slice_data_valid = dut.slice_data_error = 0;
        dut.header_ready = dut.block_ready = dut.done_ready = 0;
        dut.eval();
        tick();
        dut.rst = 0;
        dut.eval();
    }

    void truncated() {
        const Slice empty{};
        start(empty);
        dut.eval();
        for (unsigned cycle = 0; !dut.done_valid && cycle < 30; ++cycle) tick();
        require(dut.done_valid && dut.done_error && dut.bits_read == 0,
                "a truncated slice did not report its missing CABAC seed");
        dut.done_ready = 1;
        tick();
        dut.done_ready = 0;
        dut.eval();
        require(dut.event_ready, "truncated slice did not recover");
    }

    unsigned run(const Slice& slice, unsigned gap) {
        start(slice);
        unsigned cycle = 0, block_count = 0, decode_cycles = 0;
        unsigned sent = slice.prefix_size, pending = 0;
        bool initialized = false, header_seen = false;
        while (true) {
            require(cycle < 10000 + slice.rbsp.size() * (gap + 1), "native slice timed out");
            if (pending == 0 && sent < slice.rbsp.size() && cycle % (gap + 1) == 0) {
                pending = std::min<unsigned>(3, slice.rbsp.size() - sent);
                dut.slice_data = 0;
                for (unsigned index = 0; index < pending; ++index)
                    dut.slice_data |= uint32_t(slice.rbsp[sent + index]) << (8 * index);
                dut.slice_data_count = pending;
                dut.slice_data_last = sent + pending == slice.rbsp.size();
            }
            dut.slice_data_valid = pending != 0;
            dut.header_ready = cycle % (gap + 1) == gap;
            dut.block_ready = cycle % (gap + 1) == 0;
            dut.done_ready = cycle % (gap + 1) == gap;
            dut.eval();
            if (!initialized && dut.bits_read == 9) {
                require(dut.cod_range == 510 && dut.cod_offset == slice.initial_offset,
                        "initial arithmetic offset differs from native slice seed");
                initialized = true;
            }
            if (dut.slice_data_valid && dut.slice_data_ready) {
                sent += pending;
                pending = 0;
            }
            if (dut.header_valid) {
                const int delta = (dut.qp_delta & 64) ? int(dut.qp_delta) - 128 : int(dut.qp_delta);
                require(initialized && !header_seen && dut.mb_address == slice.address && dut.mb_type == slice.type &&
                        dut.transform_8x8 == slice.transform_8x8 && dut.chroma_mode == slice.chroma_mode &&
                        dut.luma_modes == slice.modes && dut.cbp_luma == slice.cbp_luma &&
                        dut.cbp_chroma == slice.cbp_chroma && dut.qp_y == slice.qp_y &&
                        dut.delta_present == slice.delta_present && delta == slice.delta && at_boundary(slice.header),
                        "header fields or post-QP arithmetic differ");
                if (slice.type != 0)
                    require(dut.intra16_mode == (slice.type - 1) % 4, "Intra16 prediction mode differs");
                if (dut.header_ready) header_seen = true;
            }
            if (dut.block_valid) {
                require(header_seen && block_count < slice.blocks.size(), "unexpected residual block");
                const Block& expected = slice.blocks[block_count];
                require(dut.block_index == block_count && dut.block_last == (block_count + 1 == slice.blocks.size()) &&
                        !dut.block_error && dut.block_coded == expected.coded &&
                        dut.block_significant == expected.significant && !(dut.block_levels != expected.levels) &&
                        at_boundary(expected.boundary), "residual or arithmetic differs at block " + std::to_string(block_count));
                if (dut.block_ready && ++block_count == slice.blocks.size()) decode_cycles = cycle + 1;
            }
            const bool complete = dut.done_valid && dut.done_ready;
            if (dut.done_valid) {
                require(!dut.done_error && dut.end_of_slice == slice.ending && at_boundary(slice.terminal) &&
                        block_count == slice.blocks.size() && sent == slice.rbsp.size(),
                        "actual terminate state or original slice drain differs");
            }
            tick();
            ++cycle;
            if (complete) return decode_cycles;
        }
    }
};
}

int main(int argc, char** argv) try {
    require(argc == 3, "expected native vectors and stall count");
    std::ifstream input(argv[1]);
    require(bool(input), "could not open native vectors");
    const unsigned gap = std::stoul(argv[2]);
    Replay replay;
    replay.truncated();
    Slice slice;
    unsigned slices = 0, blocks = 0, bits = 0, continued = 0;
    unsigned shortest = std::numeric_limits<unsigned>::max(), longest = 0;
    while (read(input, slice)) {
        try {
            const unsigned cycles = replay.run(slice, gap);
            shortest = std::min(shortest, cycles);
            longest = std::max(longest, cycles);
        } catch (const std::exception& error) {
            throw std::runtime_error("AU " + std::to_string(slice.au) + " macroblock " + std::to_string(slice.address) +
                                     ": " + error.what());
        }
        ++slices;
        blocks += slice.block_count;
        bits += slice.terminal.bits;
        continued += slice.ending == 0;
    }
    require(input.eof(), "malformed trailing native vector");
    std::cout << slices << ' ' << blocks << ' ' << bits << ' ' << continued << " 1 "
              << shortest << ' ' << longest << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
