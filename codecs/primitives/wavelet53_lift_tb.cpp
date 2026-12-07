#include "Vwavelet53_lift.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>

double sc_time_stamp() { return 0; }

static void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}

static void tick(Vwavelet53_lift& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static uint16_t read_word(std::ifstream& stream) {
    const int low = stream.get(), high = stream.get();
    require(low >= 0 && high >= 0, "truncated wavelet input");
    return low | (high << 8);
}

static void write_word(std::ofstream& stream, unsigned value, unsigned word_bits) {
    if (value & (1u << (word_bits - 1))) value |= ~((1u << word_bits) - 1);
    stream.put(static_cast<char>(value));
    stream.put(static_cast<char>(value >> 8));
}

static void replay(Vwavelet53_lift& dut, const std::string& dir, const std::string& name,
                   unsigned width, unsigned height, bool stalls, unsigned word_bits) {
    std::ifstream input(dir + "/" + name + ".in", std::ios::binary);
    std::ofstream output(dir + "/" + name + ".out", std::ios::binary);
    require(input.good() && output.good(), "could not open wavelet fixture");
    const unsigned pairs = (width + 1) / 2;
    uint64_t cycles = 0, longest = 0, first = 0, stalled = 0;
    for (unsigned row = 0; row < height; ++row) {
        const uint64_t row_start = cycles;
        dut.line_samples = width;
        dut.start_valid = 1;
        dut.eval();
        require(dut.start_ready, "wavelet line did not retire");
        tick(dut);
        ++cycles;
        dut.start_valid = 0;
        bool offered = false, held = false;
        unsigned sent = 0, received = 0, even = 0, odd = 0;
        unsigned held_even = 0, held_odd = 0, held_valid_odd = 0, held_last = 0;
        while (received != pairs) {
            if (!offered && sent < pairs && (!stalls || cycles % 11 > 2)) {
                even = read_word(input);
                odd = 2 * sent + 1 < width ? read_word(input) : 0;
                offered = true;
            }
            dut.in_even = even & ((1u << word_bits) - 1);
            dut.in_odd = odd & ((1u << word_bits) - 1);
            dut.pair_valid = offered;
            dut.out_ready = !stalls || cycles % 13 > 3;
            dut.eval();
            if (held)
                require(dut.out_valid && dut.out_even == held_even && dut.out_odd == held_odd &&
                        dut.out_has_odd == held_valid_odd && dut.out_last == held_last,
                        "wavelet output changed under backpressure");
            held = dut.out_valid && !dut.out_ready;
            held_even = dut.out_even;
            held_odd = dut.out_odd;
            held_valid_odd = dut.out_has_odd;
            held_last = dut.out_last;
            stalled += held;
            if (dut.pair_valid && dut.pair_ready) {
                ++sent;
                offered = false;
            }
            if (dut.out_valid && dut.out_ready) {
                const bool expect_odd = 2 * received + 1 < width;
                require(bool(dut.out_has_odd) == expect_odd, "incorrect odd sample flag");
                require(bool(dut.out_last) == (received + 1 == pairs), "incorrect last pair flag");
                if (!first) first = cycles;
                write_word(output, dut.out_even, word_bits);
                if (expect_odd) write_word(output, dut.out_odd, word_bits);
                ++received;
            }
            tick(dut);
            require(++cycles - row_start < 20 + 6ull * width, "wavelet line stalled");
        }
        require(sent == pairs, "wavelet consumed incorrect sample count");
        if (cycles - row_start > longest) longest = cycles - row_start;
    }
    require(input.peek() == EOF && output.good(), "wavelet file length or output write error");
    std::cout << name << ',' << width << ',' << height << ',' << stalls << ',' << cycles << ','
              << longest << ',' << first << ',' << stalled << '\n';
}

int main(int argc, char** argv) {
    if (argc != 3) return 2;
    try {
        const unsigned word_bits = std::stoul(argv[2]);
        const std::string path = argv[1];
        std::ifstream manifest(path + "/manifest.txt");
        require(manifest.good(), "could not open wavelet input manifest");
        Vwavelet53_lift dut;
        dut.rst = 1;
        tick(dut);
        dut.rst = 0;
        dut.start_valid = 1;
        dut.line_samples = 0;
        tick(dut);
        require(!dut.start_ready && !dut.out_valid, "accepted zero length wavelet line");
        dut.start_valid = 0;
        std::cout << "fixture,line_samples,lines,stalls,cycles,max_line_cycles,first_result_cycle,"
                     "output_stall_cycles\n";
        std::string name;
        unsigned width, height;
        bool stalls;
        while (manifest >> name >> width >> height >> stalls)
            replay(dut, path, name, width, height, stalls, word_bits);
        require(manifest.eof(), "could not parse wavelet input manifest");
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
