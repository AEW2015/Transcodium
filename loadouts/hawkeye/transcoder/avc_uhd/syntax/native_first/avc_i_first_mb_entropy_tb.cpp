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

struct Macroblock {
    unsigned block_count, type, transform_8x8, chroma_mode, delta_present, cbp_luma, cbp_chroma, qp_y;
    int delta;
    uint64_t modes;
    Boundary header, terminal;
    unsigned ending;
    std::vector<Block> blocks;
};

struct Slice {
    unsigned au, address, slice_qp, cabac_start, prefix_size, initial_offset;
    std::vector<Macroblock> macroblocks;
    std::vector<uint8_t> rbsp;
};

bool read(std::istream& input, Slice& slice, unsigned count) {
    std::string modes, source, levels;
    if (!(input >> slice.au)) return false;
    input >> slice.address >> slice.slice_qp >> slice.cabac_start >> slice.prefix_size >> slice.initial_offset;
    slice.macroblocks.resize(count);
    for (unsigned index = 0; index < count; ++index) {
        Macroblock& mb = slice.macroblocks[index];
        input >> mb.block_count >> mb.type >> mb.transform_8x8 >> mb.chroma_mode >> modes >> mb.delta_present
              >> mb.cbp_luma >> mb.cbp_chroma >> mb.delta >> mb.qp_y >> mb.header.bits >> mb.header.range
              >> mb.header.offset;
        require(bool(input), "incomplete macroblock header vector");
        if (index == 0) {
            input >> source;
            require(bool(input), "missing source bytes");
            slice.rbsp = bytes(source);
        }
        mb.modes = std::stoull(modes, nullptr, 16);
        mb.blocks.resize(mb.block_count);
        for (auto& block : mb.blocks) {
            input >> block.coded >> block.significant >> block.boundary.bits >> block.boundary.range
                  >> block.boundary.offset >> levels;
            require(bool(input), "incomplete block vector");
            read_wide(levels, block.levels);
        }
        input >> mb.ending >> mb.terminal.bits >> mb.terminal.range >> mb.terminal.offset;
        require(bool(input), "incomplete terminate result");
    }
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
        unsigned cycle = 0, block_count = 0, decode_cycles = 0, retired = 0;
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
                require(retired < slice.macroblocks.size(), "extra macroblock header");
                const Macroblock& mb = slice.macroblocks[retired];
                const int delta = (dut.qp_delta & 64) ? int(dut.qp_delta) - 128 : int(dut.qp_delta);
                require(initialized && !header_seen && dut.mb_address == slice.address + retired && dut.mb_type == mb.type &&
                        dut.transform_8x8 == mb.transform_8x8 && dut.chroma_mode == mb.chroma_mode &&
                        dut.luma_modes == mb.modes && dut.cbp_luma == mb.cbp_luma &&
                        dut.cbp_chroma == mb.cbp_chroma && dut.qp_y == mb.qp_y &&
                        dut.delta_present == mb.delta_present && delta == mb.delta && at_boundary(mb.header),
                        "header fields or post-QP arithmetic differ at ordinal " + std::to_string(retired));
                if (mb.type != 0)
                    require(dut.intra16_mode == (mb.type - 1) % 4, "Intra16 prediction mode differs");
                if (dut.header_ready) header_seen = true;
            }
            if (dut.block_valid) {
                require(retired < slice.macroblocks.size(), "extra residual macroblock");
                const Macroblock& mb = slice.macroblocks[retired];
                require(header_seen && block_count < mb.blocks.size(), "unexpected residual block");
                const Block& expected = mb.blocks[block_count];
                require(dut.block_index == block_count && dut.block_last == (block_count + 1 == mb.blocks.size()) &&
                        !dut.block_error && dut.block_coded == expected.coded &&
                        dut.block_significant == expected.significant && !(dut.block_levels != expected.levels) &&
                        at_boundary(expected.boundary), "residual or arithmetic differs at macroblock " +
                        std::to_string(retired) + ", block " + std::to_string(block_count));
                if (dut.block_ready && ++block_count == mb.blocks.size()) decode_cycles = cycle + 1;
            }
            if (dut.mb_terminate_valid) {
                require(retired < slice.macroblocks.size(), "extra live terminate bin");
                const Macroblock& mb = slice.macroblocks[retired];
                require(dut.mb_address == slice.address + retired && dut.mb_terminate_end == mb.ending &&
                        at_boundary(mb.terminal) && block_count == mb.blocks.size(), "live terminate bin differs");
                ++retired;
                header_seen = false;
                block_count = 0;
            }
            const bool complete = dut.done_valid && dut.done_ready;
            if (dut.done_valid) {
                const Macroblock& final = slice.macroblocks.back();
                require(!dut.done_error && dut.end_of_slice == final.ending && at_boundary(final.terminal) &&
                        retired == slice.macroblocks.size() && sent == slice.rbsp.size(),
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
    require(argc == 3 || argc == 4, "expected native vectors, stall count, and optional macroblock count");
    std::ifstream input(argv[1]);
    require(bool(input), "could not open native vectors");
    const unsigned gap = std::stoul(argv[2]);
    const unsigned count = argc == 4 ? std::stoul(argv[3]) : 1;
    require(count == 1 || count == 2, "expected one or two macroblocks");
    Replay replay;
    replay.truncated();
    Slice slice;
    unsigned slices = 0, blocks = 0, bits = 0, continued = 0;
    unsigned shortest = std::numeric_limits<unsigned>::max(), longest = 0;
    while (read(input, slice, count)) {
        try {
            const unsigned cycles = replay.run(slice, gap);
            shortest = std::min(shortest, cycles);
            longest = std::max(longest, cycles);
        } catch (const std::exception& error) {
            throw std::runtime_error("AU " + std::to_string(slice.au) + " macroblock " + std::to_string(slice.address) +
                                     ": " + error.what());
        }
        ++slices;
        for (const Macroblock& mb : slice.macroblocks) {
            blocks += mb.block_count;
            continued += mb.ending == 0;
        }
        bits += slice.macroblocks.back().terminal.bits;
    }
    require(input.eof(), "malformed trailing native vector");
    std::cout << slices << ' ' << blocks << ' ' << bits << ' ' << continued << " 1 "
              << shortest << ' ' << longest << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
