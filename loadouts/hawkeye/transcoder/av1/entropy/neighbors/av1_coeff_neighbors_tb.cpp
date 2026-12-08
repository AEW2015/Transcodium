#include "Vav1_coeff_neighbors.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <random>
#include <stdexcept>
#include <vector>

namespace {
constexpr int columns = 30, rows = 34;

void check(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

struct Coord { int x, y; };
struct Cell {
    bool written = false, nonzero = false;
    int dc = 0;
};

class Runner {
    Vav1_coeff_neighbors dut;
    std::mt19937 random{251904};
    std::vector<Coord> order;
    std::array<unsigned, 3> skip_coverage{}, sign_coverage{};
    unsigned blocks = 0, faults = 0, cropped_sign_overrides = 0;

    void tick() {
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

    void start_tile() {
        check(dut.tile_start_ready && !dut.block_start_ready, "tile start fence is missing");
        dut.tile_start_valid = 1;
        tick();
        dut.tile_start_valid = 0;
        check(!dut.tile_error && !dut.tile_complete && dut.block_start_ready, "tile start failed");
    }

    void start_block(unsigned p, Coord coord) {
        check(dut.block_start_ready && !dut.tile_start_ready, "block start fence is missing");
        dut.block_plane = p;
        dut.block_x = coord.x;
        dut.block_y = coord.y;
        dut.block_start_valid = 1;
        tick();
        dut.block_start_valid = 0;
    }

    void context(unsigned skip, unsigned sign, unsigned stalls) {
        dut.tile_start_valid = 1;
        dut.block_start_valid = 1;
        dut.block_x = 31;
        dut.block_retire_valid = 1;
        for (unsigned i = 0; i <= stalls; ++i) {
            check(dut.context_valid && dut.skip_context == skip && dut.dc_sign_context == sign &&
                  !dut.block_retire_ready && !dut.block_start_ready && !dut.tile_start_ready && !dut.tile_error,
                  "coefficient context or stall fence differs from the causal reference");
            if (i < stalls) tick();
        }
        dut.tile_start_valid = 0;
        dut.block_start_valid = 0;
        dut.block_retire_valid = 0;
        dut.context_ready = 1;
        tick();
        dut.context_ready = 0;
        check(dut.block_retire_ready && !dut.context_valid && !dut.block_start_ready, "context did not retire");
    }

    void retire(bool nz, int dc, unsigned stalls) {
        for (unsigned i = 0; i < stalls; ++i) {
            check(dut.block_retire_ready && !dut.block_start_ready && !dut.tile_start_ready, "early retirement");
            tick();
        }
        dut.retire_nonzero = nz;
        dut.retire_dc = static_cast<uint32_t>(dc) & ((1u << 21) - 1);
        dut.block_retire_valid = 1;
        tick();
        dut.block_retire_valid = 0;
    }

    void expect_fault() {
        check(dut.tile_error && dut.tile_start_ready && !dut.tile_complete && !dut.block_start_ready &&
              !dut.block_retire_ready && !dut.context_valid, "malformed tile did not fence subsequent work");
        ++faults;
    }

    void tile(unsigned mode) {
        std::array<std::array<std::array<Cell, columns>, rows>, 3> grid{};
        std::array<std::size_t, 3> index{};
        start_tile();
        for (std::size_t i = 0; i < 3 * order.size(); ++i) {
            unsigned p = mode == 0 ? i / order.size() : mode == 1 ? 2 - (i % 3) : random() % 3;
            while (index[p] == order.size()) p = (p + 1) % 3;
            auto [x, y] = order[index[p]++];
            const Cell above = y > 0 ? grid[p][y - 1][x] : Cell{true, false, 0};
            const Cell left = x > 0 ? grid[p][y][x - 1] : Cell{true, false, 0};
            check(above.written && left.written, "test order is not causal");
            const auto sign = [](int dc) { return (dc > 0) - (dc < 0); };
            const int above_units = p == 0 ? 8 : 4;
            const int left_units = y == rows - 1 ? above_units * 3 / 4 : above_units;
            const int sum = above_units * sign(above.dc) + left_units * sign(left.dc);
            if (left_units < above_units && sign(above.dc) == -sign(left.dc) && above.dc)
                ++cropped_sign_overrides;
            const unsigned skip = p == 0 ? 0 : 7 + above.nonzero + left.nonzero;
            const unsigned dc_sign = sum < 0 ? 1 : sum > 0 ? 2 : 0;
            start_block(p, {x, y});
            context(skip, dc_sign, mode == 0 ? 0 : random() % 4);
            const bool nz = random() % 5 != 0;
            const std::array<int, 7> dc_values{-1'048'576, -25, -1, 0, 1, 333, 1'048'575};
            const int dc = nz ? dc_values[random() % dc_values.size()] : 0;
            retire(nz, dc, mode == 0 ? 0 : random() % 3);
            grid[p][y][x] = {true, nz, dc};
            if (p != 0) ++skip_coverage[skip - 7];
            ++sign_coverage[dc_sign];
            ++blocks;
            check(dut.tile_complete == (i + 1 == 3 * order.size()), "tile completed at the wrong block");
            check(!dut.tile_error, "legal retirement raised an error");
        }
    }

public:
    Runner() {
        for (int y = 0; y < rows; y += 2)
            for (int x = 0; x < columns; x += 2)
                for (int dy = 0; dy < 2; ++dy)
                    for (int dx = 0; dx < 2; ++dx)
                        order.push_back({x + dx, y + dy});
        dut.rst = 1;
        dut.tile_start_valid = dut.block_start_valid = dut.context_ready = dut.block_retire_valid = 0;
        tick();
        dut.rst = 0;
        dut.eval();
    }

    void run() {
        start_tile();
        start_block(0, {1, 0});
        expect_fault();
        start_tile();
        start_block(3, {0, 0});
        expect_fault();
        start_tile();
        start_block(1, {0, 63});
        expect_fault();
        start_tile();
        start_block(1, {0, 0});
        context(7, 0, 3);
        retire(false, -1, 0);
        expect_fault();
        tile(0);
        tile(1);
        tile(2);
        for (unsigned count : skip_coverage) check(count > 0, "chroma skip context missing");
        for (unsigned count : sign_coverage) check(count > 0, "DC sign context missing");
        check(cropped_sign_overrides > 0, "cropped bottom did not override an opposite left sign");
        std::cout << blocks << ' ' << faults << ' ' << cropped_sign_overrides;
        for (unsigned count : skip_coverage) std::cout << ' ' << count;
        for (unsigned count : sign_coverage) std::cout << ' ' << count;
        std::cout << '\n';
    }
};
}

int main() try {
    Runner().run();
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
