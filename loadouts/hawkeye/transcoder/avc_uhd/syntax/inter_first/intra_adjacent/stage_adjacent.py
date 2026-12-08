"""Connect current-slice intra mode history to the reused CABAC prediction worker."""

from stage_mvd_replay import change


MODE_PORTS = """    output logic intra_chroma_context_valid,
    output logic [8:0] intra_chroma_context,
    output logic [15:0] intra_left_modes, intra_top_modes,
    output logic intra_left_chroma_nonzero, intra_top_chroma_nonzero,
"""
MODE_CONNECTIONS = """        .intra_chroma_context_valid, .intra_chroma_context,
        .intra_left_modes, .intra_top_modes, .intra_left_chroma_nonzero, .intra_top_chroma_nonzero,
"""


def stage_intra_worker(path, work):
    source = path.read_text()
    marker = "    input logic left_available, top_available, left_transform_8x8, top_transform_8x8,\n"
    source = change(source, marker, marker + """    input logic [15:0] left_luma_modes, top_luma_modes,
    input logic left_nonzero_chroma, top_nonzero_chroma,
    output logic chroma_context_valid,
    output logic [8:0] chroma_context,
""")
    source = change(source, "        .left_luma_modes(16'h2222), .top_luma_modes(16'h2222),\n"
                            "        .left_nonzero_chroma(1'b0), .top_nonzero_chroma(1'b0),",
                    "        .left_luma_modes, .top_luma_modes, .left_nonzero_chroma, .top_nonzero_chroma,")
    marker = "    assign lookup_index = worker_lookup_index[owner];\n"
    source = change(source, marker, marker + """    assign chroma_context = worker_lookup_index[PRED_WORKER];
    assign chroma_context_valid = phase == PRED && worker_lookup[PRED_WORKER] &&
                                  chroma_context >= 64 && chroma_context <= 66;
""")
    result = work / path.name
    result.write_text(source)
    return result


def stage_entropy(path):
    source = path.read_text()
    marker = "    output logic [15:0] macroblock_address,\n"
    source = change(source, marker, marker + MODE_PORTS)
    marker = "    assign commit_intra = intra_end && intra_end_ready && !intra_error && !intra_end_bit;\n"
    source = change(source, marker, marker + """
    avc_uhd_p_raster_intra_modes intra_history (
        .clk, .reset(rst), .new_slice(event_valid && event_ready), .begin_mb(mb_valid && mb_ready),
        .mb_x(macroblock_x), .mb_y(macroblock_y),
        .inter_commit(end_valid && end_ready && !end_error && !end_of_slice), .intra_commit(commit_intra),
        .intra_right_modes({intra_modes[63:60], intra_modes[47:44], intra_modes[31:28], intra_modes[15:12]}),
        .intra_bottom_modes(intra_modes[63:48]), .intra_chroma_mode,
        .left_luma_modes(intra_left_modes), .top_luma_modes(intra_top_modes),
        .left_nonzero_chroma(intra_left_chroma_nonzero), .top_nonzero_chroma(intra_top_chroma_nonzero)
    );
""")
    marker = "        .mb_address(macroblock_address), .left_available, .top_available, .left_transform_8x8, .top_transform_8x8,\n"
    source = change(source, marker, marker + """        .left_luma_modes(intra_left_modes), .top_luma_modes(intra_top_modes),
        .left_nonzero_chroma(intra_left_chroma_nonzero), .top_nonzero_chroma(intra_top_chroma_nonzero),
        .chroma_context_valid(intra_chroma_context_valid), .chroma_context(intra_chroma_context),
""")
    path.write_text(source)


def stage_top(path):
    source = path.read_text()
    marker = "    output logic [15:0] macroblock_address,\n"
    source = change(source, marker, marker + MODE_PORTS)
    marker = "    pb_p_raster_replay_top entropy (\n"
    source = change(source, marker, marker + MODE_CONNECTIONS)
    path.write_text(source)


def stage_driver(work):
    path = work / "sony_p_raster_tb.cpp"
    source = path.read_text()
    source = change(source, "check(argc == 6,", "check(argc == 7,")
    marker = "    const IntraCase intra = read_intra(argv[4]);\n"
    source = change(source, marker, marker + """    const IntraCase coded = read_intra(argv[5]);
    const IntraCase adjacent = read_intra(argv[6]);
""")
    marker = "        if (sample.x == 1024) dut.finish_intra(intra, gap);\n"
    source = change(source, marker, marker + """        if (sample.x == adjacent.address + 1) {
            dut.load_intra_weights(coded);
            dut.finish_intra(coded, gap);
            dut.check_coded_intra_edges(coded, gap);
            dut.load_intra_weights(adjacent);
            dut.finish_intra(adjacent, gap);
            dut.check_coded_intra_edges(adjacent, gap);
        }
""")
    source = change(source, """    const IntraCase coded = read_intra(argv[5]);
    dut.load_intra_weights(coded);
    dut.finish_intra(coded, gap);
    dut.check_coded_intra_edges(coded, gap);
""", "")
    source = change(source, "    check(dut.intra_publication_matches() == (sample.x >= intra.address + 240 ? 64 : 32),",
                    "    check(dut.intra_publication_matches() == 96,")
    path.write_text(source)

    include = work / "p_intra_predict.inc"
    source = include.read_text()
    source = change(source, "    void check_coded_intra_edges(const IntraCase& test, unsigned gap) {",
                    "    void check_coded_intra_edges(const IntraCase& test, unsigned) {")
    source = change(source, """        dut.slice_finish = 1;
        for (unsigned cycle = 0; !dut.slice_complete && cycle < 500; ++cycle) {
            drive_source(cycle, gap);
            tick();
        }
        check(dut.slice_complete && !dut.slice_error && bytes_accepted == source_data.size(),
              "target proof window did not drain the native CABAC bytes");
""", """        check(!dut.event_ready && !dut.slice_complete && !dut.slice_error,
              "intra publication drained or reset the continuing slice");
""")
    marker = "        bool saw_end = false;\n"
    source = change(source, marker, marker + "        bool saw_chroma_context = false;\n")
    marker = "            if (dut.intra_modes_valid) {\n"
    source = change(source, marker, """            if (dut.intra_chroma_context_valid) {
                const bool adjacent = test.address == 2699;
                check(!saw_chroma_context && dut.intra_chroma_context == (adjacent ? 65 : 64) &&
                      dut.intra_left_chroma_nonzero == adjacent && !dut.intra_top_chroma_nonzero &&
                      dut.intra_left_modes == 0x2222 && dut.intra_top_modes == 0x2222,
                      "intra chroma context or causal neighbor mode state differs");
                saw_chroma_context = true;
            }
""" + marker)
    marker = "        check(saw_skip && saw_type && saw_transform && saw_modes && saw_header && saw_end && blocks == 14 &&\n"
    source = change(source, marker, marker.replace("saw_end &&", "saw_end && saw_chroma_context &&"))
    include.write_text(source)
