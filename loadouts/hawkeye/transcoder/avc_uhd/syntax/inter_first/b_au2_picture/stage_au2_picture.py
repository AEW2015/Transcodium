"""Capture the original AU2 picture through the sealed native B RTL model."""

from pathlib import Path
import shutil

from stage_au2_prefix import change


HERE = Path(__file__).resolve().parent
RASTER = HERE.parent / "p_same_instance_picture/picture_raster.inc"


def stage(driver, prediction, work):
    text = driver.read_text()
    text = change(text, "class Predictor {\n", '#include "picture_raster.inc"\n\nclass Predictor {\n')
    text = change(text, "    const unsigned native_last;\n    const bool complete_vcl;\n",
                  "    PictureRaster picture;\n    unsigned native_first = 0, native_last = 0;\n")
    text = change(text, "        if (sample.x == 0) {\n            bytes_accepted = 0;",
                  "        if (sample.x == native_first) {\n"
                  "            check(dut.event_ready && bytes_accepted == source_data.size(), \"the previous native VCL was not drained\");\n"
                  "            bytes_accepted = 0;")
    text = change(text, "(sample.x / 240 != 0)", "((sample.x - native_first) / 240 != 0)")
    text = change(text, "    Predictor(unsigned last, bool complete) : native_last(last), complete_vcl(complete) {", "    Predictor() {")
    text = change(text, "const bool last_in_window = complete_vcl && sample.x == native_last;",
                  "const bool last_in_window = sample.x == native_last;")
    text = change(text, "                    if (value != sample.reconstructed[pos])\n",
                  "                    if (dut.recon_ready) picture.write(sample.x, pos, value);\n"
                  "                    if (value != sample.reconstructed[pos])\n")
    marker = '#include "b_intra_predict.inc"\n'
    text = change(text, marker, marker + r'''
    void set_vcl(unsigned first, unsigned last) {
        native_first = first;
        native_last = last;
        intra_replay = nullptr;
    }

    void write_picture(const char* path) const { picture.finish(path); }
''')
    entry = text.index("int main(int argc, char** argv) try {")
    text = text[:entry] + r'''int main(int argc, char** argv) try {
    check(argc == 6, "expected AU0 I420, stall schedule, VCL plan, vector directory, and I420 capture path");
    const auto reference = frames(argv[1]);
    const unsigned gap = std::stoul(argv[2]);
    std::ifstream plan(argv[3]);
    check(bool(plan), "could not open the native VCL plan");
    const std::string folder = std::string(argv[4]) + '/';
    Predictor dut;
    unsigned first, last, intra_count;
    std::string inter_name;
    while (plan >> first >> last >> intra_count >> inter_name) {
        std::ifstream input(folder + inter_name);
        check(bool(input), "could not open the private native inter vectors");
        std::vector<IntraCase> intra;
        for (unsigned i = 0; i < intra_count; ++i) {
            std::string item;
            plan >> item;
            check(bool(plan), "incomplete private native intra vector plan");
            intra.push_back(read_intra((folder + item).c_str()));
        }
        dut.set_vcl(first, last);
        NativeCase sample;
        unsigned address = first;
        unsigned next_intra = 0;
        while (read_case(input, sample)) {
            try {
                const bool reentry = next_intra < intra.size() && address == intra[next_intra].address;
                if (reentry) {
                    const auto& test = intra[next_intra++];
                    check(sample.x == address + 1, "original inter vector did not follow the intra macroblock");
                    dut.report_prefix("INTER_PREFIX", address);
                    dut.load_intra_weights(test);
                    dut.finish_intra(test, gap);
                    dut.verify_committed_edges(test);
                    ++address;
                    dut.report_prefix("INTRA_PREFIX", address);
                }
                check(sample.x == address && address <= last, "native VCL raster address differs");
                const auto prior_edges = dut.intra_publication_matches();
                const auto result = dut.predict(reference, sample, gap);
                std::cout << sample.au << ' ' << sample.x << ' ' << sample.expected.size() << ' ' << sample.mvd_updates.size();
                for (unsigned value : result) std::cout << ' ' << value;
                std::cout << '\n';
                if (reentry) {
                    const auto edges = dut.intra_publication_matches() - prior_edges;
                    check(edges == 32, "the inter successor did not read the committed west edge");
                    std::cout << "REENTRY " << address << ' ' << edges << '\n';
                    dut.report_prefix("LIVE_INTER", address + 1);
                } else if (next_intra && address == intra[next_intra - 1].address + 240) {
                    const auto edges = dut.intra_publication_matches() - prior_edges;
                    check(edges == 32, "the next picture row did not recover the intra bottom edge");
                    std::cout << "INTRA_TOP_EDGE " << address << ' ' << intra[next_intra - 1].address << ' ' << edges << '\n';
                }
                ++address;
            } catch (const std::exception& error) {
                throw std::runtime_error("native AU2 MB " + std::to_string(address) + ": " + error.what());
            }
        }
        check(input.eof() && address == last + 1 && next_intra == intra.size(), "native AU2 VCL replay count differs");
        std::cout.flush();
    }
    check(plan.eof(), "invalid original AU2 VCL plan");
    if (std::string(argv[5]) != "-") dut.write_picture(argv[5]);
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
'''
    path = work / driver.name
    path.write_text(text)
    shutil.copyfile(RASTER, work / RASTER.name)
    marker = "                        const auto actual = uint8_t(dut.intra_pixels[i/4] >> (8*(i%4)));\n"
    (work / prediction.name).write_text(change(prediction.read_text(), marker,
                                               marker + "                        picture.write_intra(test.address, outputs, i, actual);\n"))
    return path
