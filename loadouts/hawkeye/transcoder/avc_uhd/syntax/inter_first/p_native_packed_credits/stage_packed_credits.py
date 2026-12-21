"""Replay native CABAC with the ordered four-credit packed reference adapter."""

from stage_mvd_replay import change


def stage(work):
    top = work / "sony_p_raster_tb.sv"
    source = change(top.read_text(), "    avc_uhd_inter_p_packed_predict predictor (",
                    "    avc_uhd_inter_p_packed_predict #(.SELECTIVE_TAPS(1'b1), .MAX_OUTSTANDING(4)) predictor (")
    top.write_text(source)

    path = work / "sony_p_raster_tb.cpp"
    source = path.read_text()
    source = change(source, "#include <cstdint>\n", "#include <cstdint>\n#include <deque>\n")
    source = change(source, "    uint64_t model_cycles = 0;\n",
                    "    uint64_t model_cycles = 0;\n    unsigned maximum_reference_beats = 0;\n")
    source = change(source, "    uint64_t cycles() const { return model_cycles; }\n",
                    "    uint64_t cycles() const { return model_cycles; }\n"
                    "    unsigned peak_beats() const { return maximum_reference_beats; }\n")
    source = change(source, "const NativeCase& sample, unsigned gap) {\n        start(sample, gap);",
                    "const NativeCase& sample, unsigned gap, bool long_refill) {\n        start(sample, gap);")
    source = change(source, "        bool pending = false;\n        unsigned deliver_at = 0, fetches = 0, pos = 0;\n",
                    "        struct Beat { unsigned due, address; };\n"
                    "        std::deque<Beat> pending;\n"
                    "        unsigned fetches = 0, pos = 0;\n")
    source = change(source, """            dut.fetch_ready = cycle % (gap + 1) == 0;
            dut.fetch_response_valid = pending && cycle >= deliver_at;
""", """            dut.fetch_ready = pending.size() < 4 &&
                              (long_refill ? cycle % 7 >= 2 : cycle % (gap + 1) == 0);
            dut.fetch_response_valid = !pending.empty() && cycle >= pending.front().due;
            if (dut.fetch_response_valid) {
                const auto address = pending.front().address;
                for (unsigned word = 0; word < 8; ++word) {
                    dut.fetch_response_data[word] = 0;
                    for (unsigned byte = 0; byte < 4; ++byte)
                        dut.fetch_response_data[word] |= uint32_t(reference[address + word * 4 + byte]) << (8 * byte);
                }
            }
""")
    source = change(source, """                check(pending, "unexpected reference response retirement");
                pending = false;
""", """                check(!pending.empty(), "unexpected reference response retirement");
                pending.pop_front();
""")
    source = change(source, "check(!pending && dut.fetch_handle == handle", "check(pending.size() < 4 && dut.fetch_handle == handle")
    source = change(source, """                for (unsigned word = 0; word < 8; ++word) {
                    dut.fetch_response_data[word] = 0;
                    for (unsigned byte = 0; byte < 4; ++byte)
                        dut.fetch_response_data[word] |= uint32_t(reference[address + word * 4 + byte]) << (8 * byte);
                }
                deliver_at = cycle + 1 + (gap ? fetches % (gap + 1) : 0);
                pending = true;
""", """                const unsigned delay = long_refill ? 9 + cycle % 5 : 1 + (gap ? fetches % (gap + 1) : 0);
                pending.push_back({cycle + delay, address});
                maximum_reference_beats = std::max(maximum_reference_beats, unsigned(pending.size()));
""")
    source = change(source, 'check(!pending, "reference beat survived macroblock retirement");',
                    'check(pending.empty(), "reference beat survived macroblock retirement");')
    source = change(source, 'check(argc >= 5, "expected I420 reference, inter vectors, gap, and I420 output");',
                    'check(argc >= 6, "expected I420 reference, vectors, gap, output and memory timing");')
    source = change(source, "    Predictor dut;\n", """    const std::string profile = argv[5];
    check(profile == "scalar_control" || profile == "ordered_refills", "unknown memory timing profile");
    const bool long_refill = profile == "ordered_refills";
    Predictor dut;
""")
    source = change(source, "    for (int index = 5; index < argc; ++index)", "    for (int index = 6; index < argc; ++index)")
    source = change(source, "dut.predict(reference, sample, gap)", "dut.predict(reference, sample, gap, long_refill)")
    source = change(source, "    dut.write_picture(argv[4]);\n",
                    '    dut.write_picture(argv[4]);\n    std::cout << "MODEL_TOTAL " << dut.cycles() << \' \' << dut.peak_beats() << \'\\n\';\n')
    path.write_text(source)
