"""Capture one complete Sony B picture from accepted native RTL chunks."""

from pathlib import Path
import shutil
import sys


HERE = Path(__file__).resolve().parent
RASTER = HERE.parent / "p_same_instance_picture/picture_raster.inc"
sys.path.insert(0, str(HERE.parent / "b_inter_luma4"))
from stage_b_inter_luma4 import change


def stage_driver(source, intra_case, intra_predict, work):
    text = change(source.read_text(), """constexpr unsigned second_slice_start = 3840;
constexpr unsigned third_slice_start = 7920;
constexpr unsigned last_macroblock = 11999;
""", """constexpr std::array<unsigned, 8> slice_starts{0, 3840, 7920, 12000, 16080, 20160, 24240, 28320};
constexpr std::array<unsigned, 8> slice_ends{3839, 7919, 11999, 16079, 20159, 24239, 28319, 32399};

bool native_start(unsigned address) {
    return std::find(slice_starts.begin(), slice_starts.end(), address) != slice_starts.end();
}

bool native_end(unsigned address) {
    return std::find(slice_ends.begin(), slice_ends.end(), address) != slice_ends.end();
}
""")
    text = change(text, "bool read_case(std::istream& input, NativeCase& test_case) {",
                  "bool read_case(std::istream& input, NativeCase& test_case, bool has_luma4_weights) {")
    text = change(text, """    check(bool(input) && tail_bytes > 0, "invalid native inter continuation");
    test_case.tail.resize(tail_bytes);""", """    check(bool(input) && (tail_bytes || !test_case.tail.empty()), "invalid native inter continuation");
    if (tail_bytes) test_case.tail.resize(tail_bytes);""")
    text = change(text, "    read_bytes(test_case.tail);", "    if (tail_bytes) read_bytes(test_case.tail);")
    text = change(text, "    read_bytes(test_case.luma4_weights);", "    if (has_luma4_weights) read_bytes(test_case.luma4_weights);")
    text = change(text, "class Predictor {\n", '#include "picture_raster.inc"\n\nclass Predictor {\n')
    text = change(text, "    Vsony_b_intra_tb dut;\n", "    Vsony_b_intra_tb dut;\n    PictureRaster picture;\n    unsigned first_in_vcl = 0;\n")
    text = change(text, "const bool new_slice = sample.x == 0 || sample.x == second_slice_start || sample.x == third_slice_start;",
                  "const bool new_slice = native_start(sample.x);")
    text = change(text, "            bytes_accepted = 0;", "            first_in_vcl = sample.x;\n            bytes_accepted = 0;")
    marker = """            check(dut.macroblock_address == sample.x && !dut.slice_top_available,
                  "picture origin or slice-local top availability differs at the new VCL");"""
    text = change(text, marker, marker + """
            std::cout << "VCL_START " << sample.x << " 0 " << sample.x / 240 << ' '
                      << unsigned(dut.slice_top_available) << ' ' << dut.context_updates << ' '
                      << dut.bits_read << ' ' << dut.cod_range << ' ' << dut.cod_offset << '\\n';""")
    text = change(text, """        const unsigned origin = sample.x >= third_slice_start ? third_slice_start : sample.x >= second_slice_start ? second_slice_start : 0;
        check(dut.slice_top_available == ((sample.x - origin) / 240 != 0), "top neighbor crossed a native slice boundary");""",
                  """        check(dut.slice_top_available == ((sample.x - first_in_vcl) / 240 != 0),
              "top neighbor crossed a native slice boundary");""")
    text = change(text, "const bool last_in_window = sample.x + 1 == second_slice_start || sample.x + 1 == third_slice_start || sample.x == last_macroblock;",
                  "const bool last_in_window = native_end(sample.x);")
    text = change(text, """const bool original_terminates = sample.x + 1 == second_slice_start || sample.x + 1 == third_slice_start ||
                    sample.x == last_macroblock;""", "const bool original_terminates = last_in_window;")
    text = change(text, "        if (sample.x == last_macroblock) {", "        if (last_in_window) {")
    text = change(text, "                    if (value != sample.reconstructed[pos])\n",
                  "                    if (dut.recon_ready) picture.write(sample.x, pos, value);\n"
                  "                    if (value != sample.reconstructed[pos])\n")
    text = change(text, '#include "b_intra_predict.inc"\n', '#include "b_intra_predict.inc"\n\n'
                  '    void write_picture(const char* path) const { picture.finish(path); }\n')
    entry = text.index("int main(int argc, char** argv) try {")
    text = text[:entry] + r'''int main(int argc, char** argv) try {
    check(argc == 13, "expected AU0 reference, stall schedule, intra stimulus, output path, and eight VCL vectors");
    const auto reference = frames(argv[1]);
    const unsigned gap = std::stoul(argv[2]);
    const auto intra = read_intra(argv[3]);
    Predictor dut;
    dut.load_intra_weights(intra);
    bool intra_retired = false;
    for (unsigned slice = 0; slice < slice_starts.size(); ++slice) {
        std::ifstream input(argv[5 + slice]);
        check(bool(input), "could not open a private native VCL vector");
        NativeCase sample;
        unsigned address = slice_starts[slice];
        while (read_case(input, sample, slice >= 2)) {
            try {
                if (address == intra.address) {
                    check(sample.x == intra.address + 1 && !intra_retired, "embedded intra vector is out of order");
                    dut.finish_intra(intra, gap);
                    dut.verify_committed_edges(intra);
                    intra_retired = true;
                    ++address;
                }
                check(sample.x == address && address <= slice_ends[slice], "native VCL address differs");
                const auto result = dut.predict(reference, sample, gap);
                std::cout << sample.au << ' ' << sample.x << ' ' << sample.expected.size() << ' ' << sample.mvd_updates.size();
                for (unsigned value : result) std::cout << ' ' << value;
                std::cout << '\n';
                ++address;
            } catch (const std::exception& error) {
                throw std::runtime_error("native B macroblock " + std::to_string(address) + ": " + error.what());
            }
        }
        check(input.eof() && address == slice_ends[slice] + 1, "incomplete or trailing native VCL data");
    }
    check(intra_retired && dut.intra_publication_matches() == 64, "embedded B intra and its causal edge proof did not complete");
    dut.write_picture(argv[4]);
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
'''
    driver = work / source.name
    driver.write_text(text)
    shutil.copyfile(RASTER, work / RASTER.name)
    shutil.copyfile(intra_case, work / intra_case.name)
    prediction = intra_predict.read_text()
    marker = "const auto actual = uint8_t(dut.intra_pixels[i/4] >> (8*(i%4)));\n"
    prediction = change(prediction, marker, marker + "                        picture.write_intra(test.address, outputs, i, actual);\n")
    (work / intra_predict.name).write_text(prediction)
    return driver
