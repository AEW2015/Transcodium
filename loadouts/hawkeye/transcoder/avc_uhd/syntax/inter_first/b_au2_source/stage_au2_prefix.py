"""Adapt the sealed B model driver to a bounded prefix and a two-edge intra handoff."""

from pathlib import Path
import shutil
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b_inter_luma4"))
from stage_b_inter_luma4 import change


def stage(source, case, predictor, work):
    text = change(source.read_text(), """constexpr unsigned second_slice_start = 3840;
constexpr unsigned third_slice_start = 7920;
constexpr unsigned last_macroblock = 11999;
""", "")
    text = change(text, """    check(bool(input) && tail_bytes > 0, "invalid native inter continuation");
    test_case.tail.resize(tail_bytes);""", """    check(bool(input) && (tail_bytes > 0) == test_case.tail.empty(), "only the first vector may carry its VCL payload");
    if (tail_bytes) test_case.tail.resize(tail_bytes);""")
    text = change(text, "    read_bytes(test_case.tail);", "    if (tail_bytes) read_bytes(test_case.tail);")
    text = change(text, """        const bool new_slice = sample.x == 0 || sample.x == second_slice_start || sample.x == third_slice_start;
        if (new_slice) {
            if (sample.x != 0)
                check(dut.event_ready && bytes_accepted == source_data.size(), "native next slice did not follow a fully drained first VCL");""",
                  "        if (sample.x == 0) {")
    text = change(text, """            // Later slice starts exercise the running instance without a global reset.
            dut.reset = sample.x == 0;
""", "")
    marker = """            check(dut.macroblock_address == sample.x && !dut.slice_top_available,
                  "picture origin or slice-local top availability differs at the new VCL");"""
    text = change(text, marker, marker + """
            std::cout << "VCL_START " << dut.macroblock_address << ' ' << unsigned(dut.slice_top_available) << ' '
                      << dut.context_updates << ' ' << dut.bits_read << ' ' << dut.cod_range << ' ' << dut.cod_offset << '\\n';""")
    text = change(text, """        const unsigned origin = sample.x >= third_slice_start ? third_slice_start : sample.x >= second_slice_start ? second_slice_start : 0;
        check(dut.slice_top_available == ((sample.x - origin) / 240 != 0), "top neighbor crossed a native slice boundary");""",
                  "        check(dut.slice_top_available == (sample.x / 240 != 0), \"top neighbor crossed a native slice boundary\");")
    text = change(text, "const bool last_in_window = sample.x + 1 == second_slice_start || sample.x + 1 == third_slice_start || sample.x == last_macroblock;",
                  "const bool last_in_window = false;")
    text = change(text, """const bool original_terminates = sample.x + 1 == second_slice_start || sample.x + 1 == third_slice_start ||
                    sample.x == last_macroblock;""", "const bool original_terminates = false;")
    text = change(text, """        if (sample.x == last_macroblock) {
            std::cout << "VCL_END " << sample.x << ' ' << dut.bits_read << ' ' << dut.cod_range << ' '
                      << dut.cod_offset << ' ' << unsigned(dut.end_of_slice) << ' ' << bytes_accepted + 8 << '\\n';
        }
""", "")
    text = change(text, """                if (sample.x == 8914) {
                    check(dut.left_luma4_coded == 15 && dut.top_luma4_coded == 15,
                          "B inter4 effective left or top coded-block flags differ");
                }
""", "")
    marker = '#include "b_intra_predict.inc"\n'
    text = change(text, marker, marker + r'''
    void report_prefix(const char* label, unsigned next) const {
        check(dut.macroblock_address == next && !dut.event_ready && !dut.slice_complete && !dut.slice_error,
              "native prefix did not preserve the live slice at its next macroblock");
        std::cout << label << ' ' << dut.macroblock_address << ' ' << dut.bits_read << ' ' << dut.cod_range << ' '
                  << dut.cod_offset << ' ' << unsigned(dut.end_of_slice) << ' ' << bytes_accepted + 8 << '\n';
    }
''')
    entry = text.index("int main(int argc, char** argv) try {")
    text = text[:entry] + r'''int main(int argc, char** argv) try {
    check(argc == 5 || argc == 6, "expected AU0 I420, stall schedule, last inter address, native vectors, and optional intra");
    const auto reference = frames(argv[1]);
    const unsigned gap = std::stoul(argv[2]);
    const unsigned last = std::stoul(argv[3]);
    std::ifstream input(argv[4]);
    check(bool(input), "could not open the private native vectors");
    const auto intra = argc == 6 ? read_intra(argv[5]) : IntraCase{};
    Predictor dut;
    if (argc == 6) dut.load_intra_weights(intra);
    NativeCase sample;
    unsigned address = 0;
    while (read_case(input, sample)) {
        check(sample.x == address && address <= last, "native bounded VCL address differs");
        try {
            const auto result = dut.predict(reference, sample, gap);
            std::cout << sample.au << ' ' << sample.x << ' ' << sample.expected.size() << ' ' << sample.mvd_updates.size();
            for (unsigned value : result) std::cout << ' ' << value;
            std::cout << '\n';
        } catch (const std::exception& error) {
            throw std::runtime_error("native AU2 MB " + std::to_string(address) + ": " + error.what());
        }
        ++address;
    }
    check(input.eof() && address == last + 1, "native inter prefix count differs");
    dut.report_prefix("INTER_PREFIX", address);
    if (argc == 6) {
        check(address == intra.address, "native intra does not follow the proven inter prefix");
        dut.finish_intra(intra, gap);
        dut.verify_committed_edges(intra);
        dut.report_prefix("INTRA_PREFIX", address + 1);
    }
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
'''
    driver = work / source.name
    driver.write_text(text)
    shutil.copyfile(case, work / case.name)
    prediction = change(predictor.read_text(), """                check(!dut.slice_top_available && !dut.above_available && dut.west_available && !dut.above_right_available,
                      "B intra on the first slice row needs only the west edge");""",
                        """                check(dut.slice_top_available && dut.above_available && dut.west_available && dut.above_right_available,
                      "native AU2 intra requires the top, top-right and west causal edges");""")
    prediction = change(prediction, "                  << 32 << ' ' << backpressure << '\\n';",
                        "                  << test.edges.size() << ' ' << backpressure << '\\n';")
    prediction = change(prediction, '        check(intra_replay != nullptr, "embedded intra vectors were never loaded");',
                        "        if (intra_replay == nullptr) return;")
    (work / predictor.name).write_text(prediction)
    return driver
