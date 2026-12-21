"""Extend the sealed adjacent replay to the positive native slice terminator."""

from stage_mvd_replay import change


def stage_driver(work):
    path = work / "sony_p_raster_tb.cpp"
    source = path.read_text()
    source = change(source, "check(argc == 7,", "check(argc == 8,")
    marker = "    const IntraCase adjacent = read_intra(argv[6]);\n"
    source = change(source, marker, marker + "    const IntraCase final_intra = read_intra(argv[7]);\n")
    marker = "            dut.check_coded_intra_edges(adjacent, gap);\n        }\n"
    source = change(source, marker, marker + """        if (sample.x == final_intra.address + 1) {
            dut.load_intra_weights(final_intra);
            dut.finish_intra(final_intra, gap);
            dut.check_coded_intra_edges(final_intra, gap);
        }
        if (sample.x == coded.address + 240) dut.select_intra_edge_check(coded);
        if (sample.x == adjacent.address + 240) dut.select_intra_edge_check(adjacent);
        if (sample.x == final_intra.address + 240) dut.select_intra_edge_check(final_intra);
""")
    source = change(source, "    check(dut.intra_publication_matches() == 96,",
                    "    check(dut.intra_publication_matches() == 224,")
    marker = '          "intra pixels were not published to all subsequent edge reads");\n'
    source = change(source, marker, marker + "    dut.report_native_terminate();\n")
    marker = "    unsigned publication_matches = 0;\n"
    source = change(source, marker, marker + "    bool saw_native_terminate = false, saw_native_slice_complete = false;\n")
    source = change(source, "!dut.end_of_slice && cabac() == sample.end_state",
                    "dut.end_of_slice == (sample.x == 3839) && cabac() == sample.end_state")
    source = change(source, "                if (dut.end_ready) end_seen = true;\n",
                    """                if (dut.end_ready) {
                    end_seen = true;
                    if (dut.end_of_slice) saw_native_terminate = true;
                }
""")
    marker = "                drained = true;\n"
    source = change(source, marker, marker + "                if (sample.x == 3839) saw_native_slice_complete = true;\n")
    path.write_text(source)

    include = work / "p_intra_predict.inc"
    source = include.read_text()
    source += """

    void select_intra_edge_check(const IntraCase& test) { intra_replay = &test; }

    void report_native_terminate() const {
        check(saw_native_terminate && saw_native_slice_complete && bytes_accepted == source_data.size(),
              "native positive terminator or source drain was incomplete");
        std::cout << "NATIVE_TERMINATE " << dut.bits_read << ' ' << dut.cod_range << ' ' << dut.cod_offset
                  << " 1 " << bytes_accepted + 8 << ' ' << publication_matches << '\\n';
    }
"""
    include.write_text(source)
