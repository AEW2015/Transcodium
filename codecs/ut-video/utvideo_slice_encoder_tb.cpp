#include "Vutvideo_slice_encoder.h"

#include <cstdint>
#include <fstream>
#include <iostream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

double sc_time_stamp() { return 0; }

static void require(bool condition, const char* error) {
    if (!condition) throw std::runtime_error(error);
}

static void tick(Vutvideo_slice_encoder& dut) {
    dut.clk = 1;
    dut.eval();
    dut.clk = 0;
    dut.eval();
}

static void replay(Vutvideo_slice_encoder& dut, const std::string& root, const std::string& name,
                   bool stalls) {
    std::ifstream input(root + "/" + name + ".raw", std::ios::binary);
    require(input.good(), "could not open raw slice fixture");
    const std::vector<uint8_t> source{std::istreambuf_iterator<char>(input), {}};
    std::ofstream output(root + "/" + name + ".payload", std::ios::binary);
    require(output.good() && !source.empty(), "invalid Ut Video slice fixture");
    dut.slice_samples = source.size();
    dut.start_valid = 1;
    dut.eval();
    require(dut.start_ready, "previous Ut Video slice did not retire");
    tick(dut);
    dut.start_valid = 0;

    uint64_t cycles = 1, first_word = 0, sink_stalls = 0;
    size_t sent = 0, words = 0;
    uint32_t held_word = 0;
    bool held = false, held_last = false, complete = false, offered = false;
    while (!complete) {
        offered = sent < source.size() && (offered || !stalls || cycles % 19 > 2);
        uint32_t packed = 0;
        if (offered) {
            for (unsigned byte = 0; byte < 4 && sent + byte < source.size(); ++byte)
                packed |= uint32_t(source[sent + byte]) << (byte * 8);
        }
        dut.sample_data = packed;
        dut.sample_valid = offered;
        dut.word_ready = !stalls || cycles % 13 > 3;
        dut.eval();
        if (held)
            require(dut.word_valid && dut.word_data == held_word && dut.word_last == held_last,
                    "Ut Video word changed under backpressure");
        held = dut.word_valid && !dut.word_ready;
        held_word = dut.word_data;
        held_last = dut.word_last;
        sink_stalls += held;
        if (dut.sample_valid && dut.sample_ready) {
            sent += source.size() - sent > 4 ? 4 : source.size() - sent;
            offered = false;
        }
        if (dut.word_valid && dut.word_ready) {
            if (!first_word) first_word = cycles;
            for (unsigned byte = 0; byte < 4; ++byte)
                output.put(static_cast<char>(dut.word_data >> (byte * 8)));
            ++words;
            complete = dut.word_last;
        }
        tick(dut);
        require(++cycles < 100 + 2 * source.size(), "Ut Video slice encoder stalled");
    }
    require(sent == source.size() && output.good(), "Ut Video did not complete its slice");
    std::cout << name << ',' << source.size() << ',' << stalls << ',' << cycles << ','
              << words * 4 << ',' << first_word << ',' << sink_stalls << '\n';
}

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    try {
        Vutvideo_slice_encoder dut;
        dut.rst = 1;
        tick(dut);
        dut.rst = 0;
        dut.start_valid = 1;
        dut.slice_samples = 0;
        tick(dut);
        require(!dut.start_ready && !dut.word_valid, "accepted a zero-size slice");
        dut.start_valid = 0;
        const std::string root = argv[1];
        std::ifstream manifest(root + "/manifest.txt");
        require(manifest.good(), "could not open Ut Video manifest");
        std::cout << "slice,samples,stalls,cycles,encoded_bytes,first_word_cycle,sink_stall_cycles\n";
        std::string name;
        bool stalls;
        while (manifest >> name >> stalls) replay(dut, root, name, stalls);
        require(manifest.eof(), "invalid Ut Video manifest");
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
