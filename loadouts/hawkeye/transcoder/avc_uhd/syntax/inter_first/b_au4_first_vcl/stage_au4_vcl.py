"""Drain the original positive terminate and save accepted native VCL pixels."""

from stage_au2_prefix import change


def driver(text):
    text = change(text, "check(sample.x < 480 && (sample.direction == 1 || sample.direction == 4),",
                  "check(sample.x < 3840 && (sample.direction == 1 || sample.direction == 4),")
    text = change(text, "class Predictor {\n", '#include "au4_vcl_raster.inc"\n\nclass Predictor {\n    VclRaster raster;\n')
    text = change(text, "                                                 \", stock \" + std::to_string(sample.reconstructed[pos]));\n",
                  """                                                 ", stock " + std::to_string(sample.reconstructed[pos]));
                    if (dut.recon_ready)
                        raster.put(sample.x, plane, size * (reconstructed % 2) + i % size,
                                   size * (reconstructed / 2 % 2) + i / size, value);
""")
    text = change(text, "    unsigned reference_handle() const { return dut.motion_reference; }",
                  """    unsigned reference_handle() const { return dut.motion_reference; }
    void save(const char* path) const { raster.save(path); }""")
    text = change(text, '    check(argc == 7, "expected AU0/AU3 I420, stall schedule, AU4 vectors, AU3 co-located records and prefix length");',
                  '    check(argc == 8, "expected native AU4 inputs, stall schedule, first VCL count and output I420");')
    text = change(text, '    check(count > 240 && count <= 480, "expected a bounded second-row continuation");',
                  '    check(count == 3840, "expected the complete original first VCL");')
    text = change(text, "    Predictor dut(count - 1, false);", "    Predictor dut(count - 1, true);")
    text = change(text, """            dut.report_prefix(!address ? "MB0_END" : address == 1 ? "DIRECT_END" : "FIRST_ROW_END", address + 1);""",
                  """            if (address + 1 < count)
                dut.report_prefix(!address ? "MB0_END" : address == 1 ? "DIRECT_END" : "FIRST_ROW_END", address + 1);""")
    return change(text, '    std::cout << "TWO_ROW_TOTAL " << count',
                  '    dut.save(argv[7]);\n    std::cout << "VCL_TOTAL " << count')
