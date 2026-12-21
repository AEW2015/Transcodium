#include "Vav1_coeff_tile_writer.h"
#include "Vav1_coeff_tile_writer___024root.h"
#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using Endpoints = std::array<int, 4>;
struct Token {
    int kind, size32, chroma, context, value, alphabet, before, after;
};
struct Tile {
    int qindex, update;
    std::vector<Token> tokens;
    std::vector<uint8_t> bytes;
};

void require(bool valid, const std::string& message) {
    if (!valid) throw std::runtime_error(message);
}

class Runner {
    Vav1_coeff_tile_writer dut;
    uint32_t random = 0x507311c7u;

    unsigned random_gap() {
        random = 1664525u * random + 1013904223u;
        return random >> 24;
    }

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    bool token_valid() const { return dut.rootp->av1_coeff_tile_writer__DOT__cdf_token_valid; }
    bool token_ready() const { return dut.rootp->av1_coeff_tile_writer__DOT__writer_ready; }

    Endpoints endpoints() const {
        return {dut.rootp->av1_coeff_tile_writer__DOT__symbol_value, dut.rootp->av1_coeff_tile_writer__DOT__symbol_alphabet,
                dut.rootp->av1_coeff_tile_writer__DOT__icdf_before, dut.rootp->av1_coeff_tile_writer__DOT__icdf_after};
    }

    void initialize(const Tile& tile) {
        dut.tile_init_valid = 1;
        dut.tile_base_qindex = tile.qindex;
        dut.tile_enable_update = tile.update;
        dut.eval();
        require(dut.tile_init_ready && !dut.in_ready, "tile failed to fence initialization");
        tick();
        dut.tile_init_valid = 0;
    }

public:
    uint64_t cycles = 0;
    uint64_t symbols = 0;
    uint64_t bytes = 0;
    uint64_t tiles = 0;

    void reset() {
        dut.clk = 0;
        dut.rst = 1;
        dut.tile_init_valid = 0;
        dut.tile_finish_valid = 0;
        dut.in_valid = 0;
        dut.out_ready = 0;
        dut.eval();
        tick();
        dut.rst = 0;
        dut.eval();
        require(dut.tile_init_ready && !dut.in_ready && !dut.out_valid && !dut.tile_error,
                "reset failed to fence old tile state");
    }

    void check_error() {
        initialize(Tile{});
        dut.in_valid = 1;
        dut.in_size32 = 1;
        dut.in_chroma = 0;
        dut.in_kind = 5;
        dut.in_context = 3;
        dut.in_value = 0;
        dut.in_alphabet = 2;
        dut.eval();
        require(dut.in_ready, "fixture could not submit invalid context");
        tick();
        dut.in_valid = 0;
        tick();
        require(dut.tile_error && !dut.in_ready && !dut.tile_finish_ready && !token_valid(),
                "invalid CDF context escaped into the range writer");
        reset();
    }

    void check(const Tile& tile, bool stalls) {
        initialize(tile);
        size_t sent = 0;
        size_t observed = 0;
        size_t drained = 0;
        bool input_held = false;
        bool token_held = false;
        bool byte_held = false;
        Endpoints held_token{};
        int held_byte = 0;
        bool held_last = false;
        bool finishing = false;

        for (int cycle = 0; cycle < 500000; ++cycle) {
            if (sent < tile.tokens.size() && !input_held) input_held = !stalls || random_gap() % 8 != 0;
            if (input_held) {
                const Token& token = tile.tokens[sent];
                dut.in_kind = token.kind;
                dut.in_size32 = token.size32;
                dut.in_chroma = token.chroma;
                dut.in_context = token.context;
                dut.in_value = token.value;
                dut.in_alphabet = token.alphabet;
            }
            dut.in_valid = input_held;
            dut.tile_finish_valid = !finishing && sent == tile.tokens.size();
            dut.out_ready = !stalls || random_gap() % 3 != 0;
            dut.eval();
            require(!dut.tile_error, "range writer rejected a legal libaom event");

            if (token_held) require(token_valid() && endpoints() == held_token, "stalled CDF endpoint changed");
            if (token_valid() && token_ready()) {
                require(observed < tile.tokens.size(), "extra adaptive CDF result");
                const auto& expected = tile.tokens[observed];
                const Endpoints want = {expected.value, expected.alphabet, expected.before, expected.after};
                if (endpoints() != want) {
                    const auto got = endpoints();
                    std::cerr << "tile " << tiles << " q=" << tile.qindex << " event=" << observed
                              << " kind=" << expected.kind << " size32=" << expected.size32 << " chroma=" << expected.chroma
                              << " ctx=" << expected.context << " symbol=" << expected.value << " endpoints="
                              << got[2] << '/' << got[3] << " expected=" << want[2] << '/' << want[3] << '\n';
                    throw std::runtime_error("adaptive CDF output differs from libaom");
                }
                ++observed;
            }
            token_held = token_valid() && !token_ready();
            held_token = endpoints();
            if (dut.in_valid && dut.in_ready) {
                ++sent;
                input_held = false;
            }
            if (dut.tile_finish_valid && dut.tile_finish_ready) {
                require(observed == tile.tokens.size(), "tile finished with an unpublished CDF token");
                finishing = true;
            }
            if (byte_held)
                require(dut.out_valid && dut.out_byte == held_byte && dut.out_last == held_last,
                        "stalled tile byte changed");
            if (dut.out_valid && dut.out_ready) {
                require(finishing && drained < tile.bytes.size(), "unexpected tile bytes");
                if (dut.out_byte != tile.bytes[drained])
                    throw std::runtime_error("range-coded tile differs at byte " + std::to_string(drained));
                ++drained;
                require(dut.out_last == (drained == tile.bytes.size()), "incorrect tile last marker");
                require(dut.tile_length == tile.bytes.size(), "incorrect tile length");
                if (dut.out_last) {
                    tick();
                    require(dut.tile_init_ready && !dut.in_ready && !dut.out_valid, "tile drain did not retire");
                    symbols += observed;
                    bytes += drained;
                    ++tiles;
                    return;
                }
            }
            byte_held = dut.out_valid && !dut.out_ready;
            held_byte = dut.out_byte;
            held_last = dut.out_last;
            tick();
        }
        throw std::runtime_error("tile replay timed out");
    }
};

std::vector<Tile> load_tiles(const char* path) {
    std::ifstream input(path);
    std::vector<Tile> result;
    for (char record; input >> record;) {
        Tile tile{};
        require(record == 'T' && bool(input >> tile.qindex >> tile.update >> record), "invalid tile fixture");
        while (record == 'S') {
            Token token{};
            require(bool(input >> token.kind >> token.size32 >> token.chroma >> token.context >> token.value >> token.alphabet
                               >> token.before >> token.after >> record), "invalid tile token fixture");
            tile.tokens.push_back(token);
        }
        size_t length;
        std::string hex;
        require(record == 'D' && bool(input >> length >> hex) && hex.size() == 2 * length, "invalid expected tile bytes");
        for (size_t index = 0; index < length; ++index)
            tile.bytes.push_back(static_cast<uint8_t>(std::stoul(hex.substr(2 * index, 2), nullptr, 16)));
        result.push_back(std::move(tile));
    }
    require(input.eof() && !result.empty(), "tile fixtures are missing");
    return result;
}
}  // namespace

int main(int argc, char** argv) try {
    require(argc == 3, "usage: replay fixture 0|1 (stalls)");
    Runner runner;
    runner.reset();
    runner.check_error();
    for (const auto& tile : load_tiles(argv[1])) runner.check(tile, std::stoi(argv[2]) != 0);
    std::cout << "tiles=" << runner.tiles << " events=" << runner.symbols << " bytes=" << runner.bytes
              << " cycles=" << runner.cycles << '\n';
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
