#include "Vavc_i_row_neighbors.h"

#include <array>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr unsigned columns = 240, fixture_rows = 4;

void require(bool pass, const std::string& message) {
    if (!pass) throw std::runtime_error(message);
}

struct Edge {
    uint64_t metadata;
    VlWide<8> samples;
};

std::vector<Edge> read(const char* path) {
    std::ifstream input(path);
    require(bool(input), "could not open private edge vectors");
    std::vector<Edge> edges;
    Edge edge;
    std::string samples;
    while (input >> edge.metadata >> samples) {
        require(samples.size() == 64, "wrong bottom-edge width");
        for (unsigned word = 0; word < 8; ++word)
            edge.samples[word] = std::stoul(samples.substr(samples.size() - 8 * (word + 1), 8), nullptr, 16);
        edges.push_back(edge);
    }
    require(input.eof() && edges.size() == columns * fixture_rows, "incomplete UHD row fixture");
    return edges;
}

unsigned corner(const Edge& edge) {
    return ((edge.samples[7] >> 24) << 16) |
           ((edge.samples[5] >> 24) << 8) |
            (edge.samples[3] >> 24);
}

class Replay {
    Vavc_i_row_neighbors dut;
    unsigned columns_checked = 0;

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

    void compare(const std::vector<Edge>& vectors, unsigned row, unsigned x) const {
        const bool above = row != 0;
        const bool above_right = above && x + 1 < columns;
        const bool above_left = above && x != 0;
        const std::size_t start = above ? (row - 1) * columns : 0;
        const Edge zero{0, {{0, 0, 0, 0, 0, 0, 0, 0}}};
        const Edge& top = above ? vectors[start + x] : zero;
        const Edge& right = above_right ? vectors[start + x + 1] : zero;
        const unsigned left = above_left ? corner(vectors[start + x - 1]) : 0;
        require(dut.response_valid && !dut.retire_ready && !dut.request_ready, "response channel phase differs");
        require(dut.column == x && dut.top_available == above && dut.top_right_available == above_right &&
                dut.top_left_available == above_left, "neighbor availability differs");
        require(dut.top_metadata == top.metadata && !(dut.top_pixels != top.samples) &&
                dut.top_right_metadata == right.metadata && !(dut.top_right_pixels != right.samples) &&
                dut.top_left_pixels == left, "banked top or corner data differs");
    }

    void start_slice() {
        require(dut.slice_start_ready, "could not start a row-aligned slice");
        dut.slice_start_valid = 1;
        dut.eval();
        require(!dut.request_ready, "a slice start and query overlapped");
        tick();
        dut.slice_start_valid = 0;
        dut.eval();
        require(dut.request_ready && dut.column == 0, "new slice did not reset the column");
    }

    void transfer(const std::vector<Edge>& edges, unsigned row, unsigned x, unsigned gap) {
        require(dut.request_ready && dut.column == x && !dut.retire_ready, "unexpected raster column");
        dut.request_valid = 1;
        tick();
        dut.request_valid = 0;
        dut.eval();
        for (unsigned pause = 0; pause < (gap ? x % gap + 1 : 0); ++pause) {
            compare(edges, row, x);
            tick();
        }
        compare(edges, row, x);
        dut.response_ready = 1;
        tick();
        dut.response_ready = 0;
        dut.eval();
        require(dut.retire_ready && !dut.response_valid && !dut.request_ready, "retire channel phase differs");
        for (unsigned pause = 0; pause < (gap ? (x + 1) % gap : 0); ++pause) tick();
        const Edge& next = edges[row * columns + x];
        dut.retire_metadata = next.metadata;
        dut.retire_bottom_pixels = next.samples;
        dut.retire_valid = 1;
        tick();
        dut.retire_valid = 0;
        dut.eval();
        ++columns_checked;
    }

public:
    Replay() {
        dut.reset = 1;
        dut.slice_start_valid = dut.request_valid = dut.response_ready = dut.retire_valid = 0;
        dut.clk = 0;
        dut.eval();
        tick();
        dut.reset = 0;
        dut.eval();
        require(!dut.request_ready, "accepted a column without a live slice");
    }

    void run(const std::vector<Edge>& edges, unsigned gap) {
        start_slice();
        for (unsigned row = 0; row < fixture_rows; ++row)
            for (unsigned x = 0; x < columns; ++x)
                transfer(edges, row, x, gap);

        start_slice();
        for (unsigned x = 0; x < 3; ++x) transfer(edges, 0, x, gap);
        start_slice();
        transfer(edges, 0, 0, gap);
        std::cout << columns_checked << ' ' << (fixture_rows - 1) * columns << ' '
                  << (fixture_rows - 1) * (columns - 1) << ' ' << 2 << '\n';
    }
};
}

int main(int argc, char** argv) try {
    require(argc == 3, "expected private edge vectors and gap count");
    Replay replay;
    replay.run(read(argv[1]), std::stoul(argv[2]));
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
