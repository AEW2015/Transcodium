"""Allow the complete-slice test to consume original intra blocks at picture edges."""

from stage_mvd_replay import change


def stage_driver(work):
    path = work / "sony_p_raster_tb.cpp"
    source = path.read_text()
    source = change(source, "check(argc == 4,", "check(argc >= 4,")
    marker = "    Predictor dut;\n"
    source = change(source, marker, marker + """    std::vector<IntraCase> intra_cases;
    for (int index = 4; index < argc; ++index) intra_cases.push_back(read_intra(argv[index]));
""")
    marker = "    while (read_case(input, sample)) {\n"
    source = change(source, marker, marker + """        for (const auto& intra : intra_cases) {
            if (sample.x == intra.address + 1) {
                dut.load_intra_weights(intra);
                dut.finish_intra(intra, gap);
                dut.check_coded_intra_edges(intra, gap);
            }
            if (sample.x == intra.address + 240) dut.select_intra_edge_check(intra);
        }
""")
    marker = "        start(sample, gap);\n"
    source = change(source, marker, marker + "        if (intra_replay != nullptr) verify_intra_publication(sample.x);\n")
    path.write_text(source)

    include = work / "p_intra_predict.inc"
    source = include.read_text()
    source = change(source, """                check(dut.above_available && dut.west_available && dut.above_right_available,
                      "expected three available edges in current picture");""",
                    """                const bool above = test.address / 240 > dut.first_slice_row;
                const bool west = test.address % 240 != 0;
                const bool above_right = above && test.address % 240 != 239;
                check(dut.above_available == above && dut.west_available == west &&
                      dut.above_right_available == above_right,
                      "same-slice or picture-edge intra availability differs");""")
    source = change(source, """                for (unsigned i = 0; i < 16; ++i)
                    check(byte(dut.above_luma[i/4], i%4) == test.edges[expected++], "current-picture above luma differs");
                for (unsigned i = 0; i < 16; ++i)
                    check(byte(dut.west_luma[i/4], i%4) == test.edges[expected++], "current-picture west luma differs");
                for (auto edge : {dut.above_right_luma, dut.above_cb, dut.west_cb, dut.above_cr, dut.west_cr})
                    for (unsigned i = 0; i < 8; ++i)
                        check(byte(edge, i) == test.edges[expected++], "current-picture chroma or above-right edge differs");
                for (auto value : {dut.corner_luma, dut.corner_cb, dut.corner_cr})
                    check(value == test.edges[expected++], "current-picture corner differs");
""", """                for (unsigned i = 0; i < 16; ++i, ++expected)
                    if (above) check(byte(dut.above_luma[i/4], i%4) == test.edges[expected], "current-picture above luma differs");
                for (unsigned i = 0; i < 16; ++i, ++expected)
                    if (west) check(byte(dut.west_luma[i/4], i%4) == test.edges[expected], "current-picture west luma differs");
                const std::array<uint64_t, 5> other_edges{dut.above_right_luma, dut.above_cb, dut.west_cb, dut.above_cr, dut.west_cr};
                const std::array<bool, 5> present{above_right, above, west, above, west};
                for (unsigned edge = 0; edge < other_edges.size(); ++edge)
                    for (unsigned i = 0; i < 8; ++i, ++expected)
                        if (present[edge]) check(byte(other_edges[edge], i) == test.edges[expected],
                                                 "current-picture chroma or above-right edge differs");
                for (auto value : {dut.corner_luma, dut.corner_cb, dut.corner_cr}) {
                    if (above && west) check(value == test.edges[expected], "current-picture corner differs");
                    ++expected;
                }
""")
    include.write_text(source)
