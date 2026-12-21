"""Adapt the sealed single-bit CABAC checker to an independent refill stream."""


def change(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"expected one sealed CABAC checker anchor for {before!r}")
    return text.replace(before, after)


def corpus_driver(text):
    text = text.replace("Vavc_cabac_bin_decoder", "Vavc_cabac_window_tb")
    text = change(text, "#include <array>\n", "#include <algorithm>\n#include <array>\n")
    text = change(text, "    size_t cycles = 0, sent = 0, completed = 0, consumed = 0;",
                  "    size_t cycles = 0, sent = 0, completed = 0, consumed = 0, filled = 0, wide_takes = 0;")
    text = change(text, "    bool bit_pending = false, event_pending = false, response_held = false;", """    unsigned fill_pending = 0, packed = 0;
    bool event_pending = false, response_held = false;
    std::array<unsigned, 10> takes{};
    dut.source_end = 0;""")
    text = change(text, """            dut.bit_valid = 1;
            dut.eval();
            check(!dut.start_ready && !dut.cmd_ready && !dut.bit_ready, "reset accepted a transfer", completed);""",
                  """            dut.fill_valid = 1;
            dut.eval();
            check(!dut.start_ready && !dut.cmd_ready && !dut.fill_ready && !dut.take_count,
                  "reset accepted a transfer", completed);""")
    text = change(text, """            dut.rst = 0;
            ++sent;""", """            dut.rst = 0;
            filled = consumed;  // Preserve source cursor across synthetic non-byte-aligned trace resets.
            fill_pending = 0;
            ++sent;""")
    text = change(text, """        if (consumed < bits.size()) bit_pending |= no_stalls || rng() % 3 != 0;""",
                  """        if (!fill_pending && filled < bits.size() && (no_stalls || rng() % 3 != 0)) {
            const unsigned width = no_stalls ? 8 : seed == 11965 ? 1 : 1 + rng() % 8;
            fill_pending = std::min<unsigned>(width, bits.size() - filled);
            packed = 0;
            for (unsigned bit = 0; bit < fill_pending; ++bit) packed |= unsigned(bits[filled + bit] == '1') << (7 - bit);
        }""")
    text = change(text, """        dut.bit_valid = bit_pending;
        dut.bit_data = bit_pending && bits[consumed] == '1';""", """        dut.fill_valid = fill_pending != 0;
        dut.fill_count = fill_pending;
        dut.fill_data = packed;
        dut.source_end = filled == bits.size();""")
    start = text.index("        if (dut.bit_ready) {")
    end = text.index("        tick(dut);", start)
    text = text[:start] + """        check(!dut.truncated && dut.take_count <= 9 && consumed + dut.take_count <= filled,
              "over-consumed the filled arithmetic window", completed);
        consumed += dut.take_count;
        if (dut.take_count) ++takes[dut.take_count];
        wide_takes += dut.take_count >= 2;
        if (dut.fill_valid && dut.fill_ready) {
            filled += fill_pending;
            fill_pending = 0;
        } else if (!dut.fill_valid && filled < bits.size()) ++input_stalls;
""" + text[end:]
    text = change(text, "    dut.bit_valid = 1;", "    dut.fill_valid = 1;")
    text = change(text, "    check(!dut.bit_ready && !dut.rsp_valid && !dut.start_done,",
                  "    check(!dut.take_count && !dut.rsp_valid && !dut.start_done,")
    text = change(text, '    std::cout << "seed="', """    check(takes[7] > 0 && takes[9] > 0, "missing max-shift and initialization window", completed);
    std::cout << "wide_takes=" << wide_takes << " seven_bit_takes=" << takes[7] << " init_takes=" << takes[9] << ' ';
    std::cout << "seed=" """.rstrip())
    text = change(text, "int main(int argc, char** argv)", '#include "window_eos_cases.inc"\n\nint main(int argc, char** argv)')
    return change(text, "    replay(bits, read_events(input), std::stoul(argv[2]));",
                  "    replay(bits, read_events(input), std::stoul(argv[2]));\n    eos_cases();")
