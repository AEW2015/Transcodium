#include "Vavc_cabac_slice_feeder_test_top.h"

#include <algorithm>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <iterator>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

using Bytes = std::vector<unsigned char>;

struct Word {
    unsigned value = 0, count = 0;
    bool last = false, error = false;
};

static void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
}

static std::vector<Word> pack(const Bytes& bytes, bool separate_last = false) {
    std::vector<Word> groups;
    for (size_t index = 0; index < bytes.size();) {
        Word group;
        group.count = std::min<size_t>(1 + (groups.size() + 2) % 3, bytes.size() - index);
        for (unsigned lane = 0; lane < group.count; ++lane) group.value |= unsigned(bytes[index++]) << (8 * lane);
        group.last = index == bytes.size() && !separate_last;
        groups.push_back(group);
    }
    if (separate_last) groups.push_back(Word{0, 0, true, false});
    return groups;
}

class Bench {
public:
    Bench() {
        dut.clk = 0;
        dut.rst = 1;
        tick();
        dut.rst = 0;
    }

    void open(const Bytes& prefix, unsigned offset, bool prefix_last, bool decoder,
              std::vector<Word> continuation) {
        dut.use_decoder = decoder;
        for (unsigned word = 0; word < 5; ++word) dut.event_prefix[word] = 0;
        for (size_t index = 0; index < prefix.size(); ++index) {
            const size_t lane = prefix.size() - 1 - index;
            dut.event_prefix[lane / 4] |= unsigned(prefix[index]) << (8 * (lane % 4));
        }
        dut.event_prefix_bytes = prefix.size();
        dut.event_cabac_start_byte = offset;
        dut.event_prefix_last = prefix_last;
        dut.event_valid = 1;
        dut.eval();
        require(dut.event_ready, "overlapping header event");
        tick();
        dut.event_valid = 0;
        groups = std::move(continuation);
        prefix_bits = offset <= prefix.size() ? (prefix.size() - offset) * 8 : 0;
        next_group = 0;
        offered = false;
        start_held = false;
        bit_held = false;
        received.clear();
        starts = early_groups = source_stalls = sink_stalls = 0;
    }

    void step(bool demand, bool finishing = false) {
        if (next_group < groups.size() && rng() % 4 != 0) offered = true;
        const Word group = offered ? groups[next_group] : Word{};
        dut.slice_data_valid = offered;
        dut.slice_data = group.value;
        dut.slice_data_count = group.count;
        dut.slice_data_last = group.last;
        dut.slice_data_error = group.error;
        dut.mock_start_ready = rng() % 4 == 0;
        dut.mock_bit_ready = demand && rng() % 3 != 0;
        dut.slice_finish = finishing;
        dut.eval();

        require(!start_held || dut.start_valid, "start valid dropped under backpressure");
        require(!bit_held || (dut.bit_valid && dut.bit_data == held_bit), "bit changed under backpressure");
        start_held = dut.start_valid && !dut.start_ready && !finishing;
        bit_held = dut.bit_valid && !dut.bit_ready && !finishing;
        held_bit = dut.bit_data;
        if (dut.start_valid && dut.start_ready) ++starts;
        if (offered && dut.slice_data_ready) {
            early_groups += received.size() < prefix_bits;
            ++next_group;
            offered = false;
        } else if (offered) {
            ++source_stalls;
        }
        if (dut.bit_valid && dut.bit_ready) received.push_back(dut.bit_data);
        if (bit_held) ++sink_stalls;
        tick();
    }

    void finish(bool error) {
        step(false, true);
        for (size_t cycle = 0; !dut.slice_complete && cycle < 8 * groups.size() + 256; ++cycle) {
            require(!dut.event_ready && !dut.start_valid && !dut.bit_valid, "drain leaked a transaction");
            step(false);
        }
        require(dut.slice_complete && dut.event_ready && dut.slice_error == error, "slice completion or error differs");
        require(next_group == groups.size(), "slice released before its continuation was drained");
        step(false);
        require(!dut.slice_complete, "slice completion was not a pulse");
    }

    void all_bits(const Bytes& expected) {
        for (size_t cycle = 0; !dut.source_exhausted && cycle < 32 * expected.size() + 256; ++cycle)
            step(received.size() < expected.size() * 8);
        require(dut.source_exhausted && !dut.slice_error && starts == 1, "bit stream did not exhaust cleanly");
        verify(expected);
        finish(false);
    }

    void initialized(unsigned expected) {
        await_initialized(expected);
        finish(false);
    }

    void first_skip(unsigned address, unsigned slice_type, int qp, unsigned init_id, unsigned initial, bool skipped) {
        await_initialized(initial);
        dut.slice_model = init_id + 1;
        dut.slice_qpy = qp & 127;
        dut.mb_slice_type = slice_type;
        dut.mb_address = address;
        dut.mb_valid = 1;
        dut.result_ready = 0;
        dut.eval();
        require(dut.mb_ready, "macroblock request not accepted after arithmetic initialization");
        step(false);
        dut.mb_valid = 0;

        for (unsigned cycle = 0; !dut.result_valid && cycle < 64; ++cycle) step(false);
        const unsigned expected_context = (slice_type == 1 || slice_type == 6) ? 24 : 11;
        for (unsigned hold = 0; hold < 3; ++hold) {
            require(dut.result_valid && !dut.result_error && dut.result_context_valid && dut.result_address == address &&
                        dut.result_context_index == expected_context && dut.result_skipped == skipped,
                    "first macroblock skip or context differs from reference, address " + std::to_string(address));
            step(false);
        }
        dut.result_ready = 1;
        step(false);
        require(!dut.result_valid && received.size() >= 9 && received.size() <= 16,
                "first macroblock response or bit extent differs");
        finish(false);
    }

    void truncated(unsigned available_bits) {
        for (unsigned cycle = 0; !dut.slice_error && cycle < 256; ++cycle) step(false);
        require(dut.slice_error && dut.source_exhausted && !dut.decoder_start_done && received.size() == available_bits,
                "partial nine-bit initialization did not report end-of-input");
        finish(true);
    }

    void invalid_prefix() {
        step(false);
        require(dut.slice_complete && dut.slice_error && !dut.start_valid && starts == 0,
                "invalid prefix did not retire without starting arithmetic");
    }

    size_t starts = 0, early_groups = 0, source_stalls = 0, sink_stalls = 0;

private:
    void await_initialized(unsigned expected) {
        for (size_t cycle = 0; !dut.decoder_start_done && cycle < 512; ++cycle) step(false);
        require(dut.decoder_start_done && !dut.decoder_start_error && !dut.slice_error,
                "decoder did not initialize from prefetched and continued bits");
        require(starts == 1 && received.size() == 9 && dut.cod_range == 510 && dut.cod_offset == expected,
                "decoder consumed wrong initial offset or bit count");
    }

    void tick() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
    }

    void verify(const Bytes& expected) const {
        require(received.size() == expected.size() * 8, "received wrong number of bits");
        for (size_t index = 0; index < received.size(); ++index)
            require(received[index] == ((expected[index / 8] >> (7 - index % 8)) & 1),
                    "received wrong MSB-first bit at position " + std::to_string(index));
    }

    Vavc_cabac_slice_feeder_test_top dut;
    std::mt19937 rng{427305};
    std::vector<Word> groups;
    std::vector<bool> received;
    size_t next_group = 0, prefix_bits = 0;
    bool offered = false, start_held = false, bit_held = false, held_bit = false;
};

static Bytes from_hex(const std::string& hex) {
    Bytes result;
    require(hex.size() % 2 == 0, "invalid hex fixture size");
    for (size_t index = 0; index < hex.size(); index += 2)
        result.push_back(std::stoul(hex.substr(index, 2), nullptr, 16));
    return result;
}

static void synthetic() {
    const Bytes window{0x18, 0xa3, 0xb6, 0x21, 0x7b, 0x40, 0x0f, 0xa7, 0x26,
                       0x0e, 0xcf, 0x37, 0x09, 0x55, 0xf3, 0x86, 0x76, 0xd2};
    Bench bench;
    bench.open(window, 16, true, false, {});
    bench.all_bits({0x76, 0xd2});
    const Bytes continuation{0xab, 0x90, 0x12, 0xc7, 0xee, 0x00, 0x7c};
    bench.open(window, 17, false, false, pack(continuation));
    bench.all_bits({0xd2, 0xab, 0x90, 0x12, 0xc7, 0xee, 0x00, 0x7c});
    require(bench.early_groups && bench.source_stalls && bench.sink_stalls, "missing Prefetch/continuation stall coverage");
    bench.open(window, 18, false, false, pack({0x81}, true));
    bench.all_bits({0x81});
    bench.open(window, 15, false, false, pack(continuation, true));
    bench.finish(false);  // Retire without consuming any of the prefetched or continued payload.
    bench.open(window, 19, true, false, {});
    bench.invalid_prefix();
    bench.open(window, 17, false, false, {Word{0, 0, false, true}});
    bench.finish(true);  // A framer fault can retire the NAL without a normal EOP token.

    Bench decoder;
    decoder.open(window, 17, false, true, pack(continuation));
    decoder.initialized(421);
    Bench short_input;
    short_input.open(window, 17, true, true, {});
    short_input.truncated(8);
    Bench empty_input;
    empty_input.open(window, 18, false, true, pack({}, true));
    empty_input.truncated(0);
    Bench skip_one;
    skip_one.open({0}, 0, false, true, pack({0, 0}));
    skip_one.first_skip(0, 5, 24, 0, 0, true);
    Bench skip_zero;
    skip_zero.open({0xfe}, 0, false, true, pack({0x80, 0}));
    skip_zero.first_skip(240, 6, 24, 0, 509, false);
    std::cout << "synthetic slice feeder scenarios passed\n";
}

static void camera(const char* path) {
    std::ifstream vectors(path);
    std::string tag, prefix_hex, filename;
    unsigned offset, initial;
    bool prefix_last;
    while (vectors >> tag >> offset >> initial >> prefix_last >> prefix_hex >> std::quoted(filename)) {
        Bytes prefix = from_hex(prefix_hex);
        std::ifstream contents(filename, std::ios::binary);
        require(bool(contents), "could not open Sony continuation");
        const Bytes continuation{std::istreambuf_iterator<char>(contents), {}};
        Bytes expected(prefix.begin() + offset, prefix.end());
        expected.insert(expected.end(), continuation.begin(), continuation.end());
        auto words = pack(continuation, true);
        Bench bits;
        bits.open(prefix, offset, prefix_last, false, words);
        bits.all_bits(expected);
        Bench arithmetic;
        arithmetic.open(prefix, offset, prefix_last, true, std::move(words));
        arithmetic.initialized(initial);
        std::cout << "sony_slice=" << tag << " offset=" << initial << " cabac_bytes=" << expected.size() << '\n';
    }
    require(vectors.eof(), "malformed Sony feeder vectors");
}

static void first_macroblocks(const char* path) {
    std::ifstream input(path);
    unsigned au, address, slice_type, init_id, initial;
    int qp;
    bool skipped;
    size_t p_slices = 0, b_slices = 0, skipped_slices = 0;
    std::string prefix_hex;
    while (input >> au >> address >> slice_type >> qp >> init_id >> initial >> skipped >> prefix_hex) {
        const Bytes bits = from_hex(prefix_hex);
        require(bits.size() == 8 && init_id < 3 && -64 <= qp && qp <= 63 && address < 65536 &&
                    (slice_type == 0 || slice_type == 1 || slice_type == 5 || slice_type == 6),
                "invalid Sony first-macroblock fixture");
        // Keep camera CABAC bytes intact, with a synthetic header window to force a split init.
        const Bytes prefix{0x50, 0x60, 0x70, 0x80, bits.front()};
        const Bytes continuation(bits.begin() + 1, bits.end());
        Bench bench;
        bench.open(prefix, 4, false, true, pack(continuation));
        try {
            bench.first_skip(address, slice_type, qp, init_id, initial, skipped);
        } catch (const std::exception& error) {
            throw std::runtime_error("Sony AU " + std::to_string(au) + ": " + error.what());
        }
        (slice_type == 0 || slice_type == 5 ? p_slices : b_slices)++;
        skipped_slices += skipped;
    }
    require(input.eof() && p_slices > 0 && b_slices > 0, "incomplete Sony P/B first-macroblock fixture");
    std::cout << "sony_first_mb_skip p_slices=" << p_slices << " b_slices=" << b_slices
              << " skipped=" << skipped_slices << " coded=" << p_slices + b_slices - skipped_slices << '\n';
}

int main(int argc, char** argv) try {
    synthetic();
    for (int index = 1; index < argc; index += 2) {
        require(index + 1 < argc, "missing fixture path");
        const std::string flag = argv[index];
        if (flag == "--camera") camera(argv[index + 1]);
        else if (flag == "--first-skip") first_macroblocks(argv[index + 1]);
        else throw std::runtime_error("unknown test flag " + flag);
    }
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
