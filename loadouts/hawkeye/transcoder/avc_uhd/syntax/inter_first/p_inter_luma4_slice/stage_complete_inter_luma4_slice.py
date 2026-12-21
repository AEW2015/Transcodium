"""Add complete native-slice termination and per-MB CBF edge checks to the tx4 replay."""

from stage_mvd_replay import change


def stage_driver(work):
    path = work / "sony_p_raster_tb.cpp"
    source = path.read_text()
    marker = "    bool window_end, skipped;\n"
    source = change(source, marker, marker + "    bool source_slice_start, source_terminate;\n"
                    "    unsigned expected_left_cbf, expected_top_cbf;\n")
    marker = "    input >> test_case.cbp_context >> test_case.transform_context >> test_case.window_end;\n"
    source = change(source, marker, marker +
                    "    input >> test_case.source_slice_start >> test_case.source_terminate\n"
                    "          >> test_case.expected_left_cbf >> test_case.expected_top_cbf;\n")
    marker = "    uint64_t model_cycles = 0;\n"
    source = change(source, marker, marker + "    bool native_started = false;\n")
    source = change(source, "        const bool new_slice = sample.x == 0 || sample.x == 3840 || sample.x == 7920;",
                    "        const bool new_slice = sample.source_slice_start;")
    source = change(source, "            dut.reset = 1;\n",
                    "            dut.reset = !native_started;\n            native_started = true;\n")
    source = change(source, "dut.end_of_slice == (sample.x == 3839 || sample.x == 7919)",
                    "dut.end_of_slice == sample.source_terminate")
    source = change(source, "if (sample.x == 3839 || sample.x == 7919) saw_native_slice_complete",
                    "if (sample.source_terminate) saw_native_slice_complete")
    source = change(source, """                if (sample.x == 8674) {
                    check(dut.left_luma4_coded == 0 && dut.top_luma4_coded == 15,
                          "effective 4x4 CBF edge metadata differs");
                }
""", """                check(dut.left_luma4_coded == sample.expected_left_cbf &&
                      dut.top_luma4_coded == sample.expected_top_cbf,
                      "effective 4x4 CBF edge metadata differs");
""")
    marker = "            std::cout << ' ' << dut.cycles() - start << '\\n';\n"
    source = change(source, marker, marker + "            if (sample.source_terminate) dut.report_native_terminate();\n")
    path.write_text(source)
