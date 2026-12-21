"""Capture accepted inter and intra output samples into one full I420 raster."""

from pathlib import Path
import shutil

from stage_mvd_replay import change

HERE = Path(__file__).resolve().parent


def stage_driver(work):
    driver = work / "sony_p_raster_tb.cpp"
    source = driver.read_text()
    shutil.copyfile(HERE / "picture_raster.inc", work / "picture_raster.inc")
    source = change(source, "class Predictor {\n", '#include "picture_raster.inc"\n\nclass Predictor {\n')
    source = change(source, "    Vsony_p_raster_tb dut;\n", "    Vsony_p_raster_tb dut;\n    PictureRaster picture;\n")
    source = change(source, "        if (new_slice && sample.x != 0) {", "        if (new_slice) {")
    source = change(source, "bool(input) && tail_bytes > 0 && tail_bytes < 131072",
                    "bool(input) && tail_bytes < 131072")
    source = change(source, "    read_bytes(test_case.tail);\n", "    if (tail_bytes) read_bytes(test_case.tail);\n")
    source = change(source, '    check(bool(input), "incomplete native inter syntax or reconstruction reference");',
                    '    check(bool(input) && test_case.source_slice_start == (tail_bytes != 0),\n'
                    '          "incomplete native inter syntax or misplaced VCL payload");')
    source = change(source, "source_data == sample.tail", "sample.tail.empty()")
    source = change(source, "                    if (value != sample.reconstructed[pos])\n",
                    "                    if (dut.recon_ready) picture.write(sample.x, pos, value);\n"
                    "                    if (value != sample.reconstructed[pos])\n")
    source = change(source, "    uint64_t cycles() const { return model_cycles; }\n",
                    "    uint64_t cycles() const { return model_cycles; }\n"
                    "    void write_picture(const char* path) const { picture.finish(path); }\n")
    source = change(source, '    check(argc >= 4, "expected native I420 reference, inter vectors, and stall count");',
                    '    check(argc >= 5, "expected I420 reference, inter vectors, gap, and I420 output");')
    source = change(source, "    for (int index = 4; index < argc; ++index) intra_cases.push_back(read_intra(argv[index]));",
                    "    for (int index = 5; index < argc; ++index) intra_cases.push_back(read_intra(argv[index]));\n"
                    "    std::size_t next_intra = 0;")
    source = change(source, """        for (const auto& intra : intra_cases) {
            if (sample.x == intra.address + 1) {
                dut.load_intra_weights(intra);
                dut.finish_intra(intra, gap);
                dut.check_coded_intra_edges(intra, gap);
            }
            if (sample.x == intra.address + 240) dut.select_intra_edge_check(intra);
        }
""", """        while (next_intra < intra_cases.size() && intra_cases[next_intra].address < sample.x) {
            const auto& intra = intra_cases[next_intra++];
            dut.load_intra_weights(intra);
            dut.finish_intra(intra, gap);
            if (intra.address != 1023) dut.check_coded_intra_edges(intra, gap);
        }
        for (const auto& intra : intra_cases)
            if (sample.x == intra.address + 240 || sample.x == intra.address + 1)
                dut.select_intra_edge_check(intra);
""")
    source = change(source, '    check(input.eof(), "unexpected trailing inter vectors");',
                    '    check(input.eof() && next_intra == intra_cases.size(), "unexpected trailing picture vectors");\n'
                    '    dut.write_picture(argv[4]);')
    driver.write_text(source)

    intra = work / "p_intra_predict.inc"
    source = intra.read_text()
    marker = "const auto actual = uint8_t(dut.intra_pixels[i/4] >> (8*(i%4)));\n"
    source = change(source, marker, marker + "                        picture.write_intra(test.address, outputs, i, actual);\n")
    intra.write_text(source)
