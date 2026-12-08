"""Use the sealed third-VCL RTL with runtime picture bounds and compact vectors."""

from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
INTER4 = HERE.parent / "b_inter_luma4"
sys.path.insert(0, str(INTER4))
from stage_b_inter_luma4 import change


def stage_driver(source, work):
    text = change(source.read_text(), """constexpr unsigned second_slice_start = 3840;
constexpr unsigned third_slice_start = 7920;
constexpr unsigned last_macroblock = 11999;
""", "")
    text = change(text, '#include "b_intra_case.inc"\n\n', "")
    text = change(text, """    const IntraCase* intra_replay = nullptr;
    unsigned publication_matches = 0;
""", "    const unsigned first_macroblock, last_macroblock;\n")
    text = change(text, """    check(bool(input) && tail_bytes > 0, "invalid native inter continuation");
    test_case.tail.resize(tail_bytes);""",
                  """    check(bool(input) && (tail_bytes > 0) == test_case.tail.empty(), "only the first vector may carry its VCL payload");
    if (tail_bytes) test_case.tail.resize(tail_bytes);""")
    text = change(text, "    read_bytes(test_case.tail);", "    if (tail_bytes) read_bytes(test_case.tail);")
    text = change(text, """        const bool new_slice = sample.x == 0 || sample.x == second_slice_start || sample.x == third_slice_start;
        if (new_slice) {
            if (sample.x != 0)
                check(dut.event_ready && bytes_accepted == source_data.size(), "native next slice did not follow a fully drained first VCL");""",
                  """        if (sample.x == first_macroblock) {
            check(dut.event_ready && source_data.empty(), "native VCL requires a fresh decoder");""")
    text = change(text, """            // Later slice starts exercise the running instance without a global reset.
            dut.reset = sample.x == 0;
""", "")
    marker = """            check(dut.macroblock_address == sample.x && !dut.slice_top_available,
                  "picture origin or slice-local top availability differs at the new VCL");"""
    text = change(text, marker, marker + """
            std::cout << "VCL_START " << sample.x << " 0 " << sample.x / 240 << ' '
                      << unsigned(dut.slice_top_available) << ' ' << dut.context_updates << ' '
                      << dut.bits_read << ' ' << dut.cod_range << ' ' << dut.cod_offset << '\\n';""")
    text = change(text, """        const unsigned origin = sample.x >= third_slice_start ? third_slice_start : sample.x >= second_slice_start ? second_slice_start : 0;
        check(dut.slice_top_available == ((sample.x - origin) / 240 != 0), "top neighbor crossed a native slice boundary");""",
                  """        check(dut.slice_top_available == ((sample.x - first_macroblock) / 240 != 0),
              "top neighbor crossed a native slice boundary");""")
    text = change(text, "    Predictor() {",
                  "    Predictor(unsigned first, unsigned last) : first_macroblock(first), last_macroblock(last) {")
    text = change(text, "        verify_intra_publication(sample.x);\n", "")
    text = change(text, """const bool last_in_window = sample.x + 1 == second_slice_start || sample.x + 1 == third_slice_start || sample.x == last_macroblock;""",
                  "const bool last_in_window = sample.x == last_macroblock;")
    text = change(text, """const bool original_terminates = sample.x + 1 == second_slice_start || sample.x + 1 == third_slice_start ||
                    sample.x == last_macroblock;""", "const bool original_terminates = last_in_window;")
    text = change(text, """                if (sample.x == 8914) {
                    check(dut.left_luma4_coded == 15 && dut.top_luma4_coded == 15,
                          "B inter4 effective left or top coded-block flags differ");
                }
""", "")
    text = change(text, '#include "b_intra_predict.inc"\n', "")
    entry = text.index("int main(int argc, char** argv) try {")
    text = text[:entry] + r'''int main(int argc, char** argv) try {
    check(argc == 6, "expected L1 picture, stall count, first and last MB, and original VCL vectors");
    const auto reference = frames(argv[1]);
    const unsigned gap = std::stoul(argv[2]);
    const unsigned first = std::stoul(argv[3]);
    const unsigned last = std::stoul(argv[4]);
    Predictor dut(first, last);
    std::ifstream input(argv[5]);
    check(bool(input), "could not open private native source vectors");
    NativeCase sample;
    unsigned address = first;
    while (read_case(input, sample)) {
        check(sample.x == address && address <= last, "native VCL macroblock order differs");
        try {
            const auto result = dut.predict(reference, sample, gap);
            std::cout << sample.au << ' ' << sample.x << ' ' << sample.expected.size() << ' ' << sample.mvd_updates.size();
            for (unsigned value : result) std::cout << ' ' << value;
            std::cout << '\n';
        } catch (const std::exception& error) {
            throw std::runtime_error("native AU " + std::to_string(sample.au) + " macroblock " + std::to_string(sample.x) + ": " + error.what());
        }
        ++address;
    }
    check(input.eof() && address == last + 1, "incomplete native VCL vectors");
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
'''
    path = work / source.name
    path.write_text(text)
    return path
