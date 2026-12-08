"""Adapt the verified per-macroblock checks to one uninterrupted source slice."""

from stage_inter_toprow import TOP
from stage_mvd_replay import change


FEED = r"""    std::vector<uint8_t> source_data;
    unsigned bytes_accepted = 0, prior_commits = 0;
    bool send_pending = false;

    void drive_source(unsigned cycle, unsigned gap) {
        const unsigned group = std::min<unsigned>(3, source_data.size() - bytes_accepted);
        if (group && cycle % (gap + 1) == 0) send_pending = true;
        dut.slice_data_valid = send_pending;
        dut.slice_data_count = group;
        dut.slice_data_last = group && bytes_accepted + group == source_data.size();
        dut.slice_data = 0;
        for (unsigned byte = 0; byte < group; ++byte)
            dut.slice_data |= uint32_t(source_data[bytes_accepted + byte]) << (8 * byte);
    }

    void tick() {
        dut.eval();
        const bool taken = dut.slice_data_valid && dut.slice_data_ready;
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        if (taken) {
            bytes_accepted += dut.slice_data_count;
            send_pending = false;
            dut.slice_data_valid = 0;
        }
        dut.eval();
    }
"""


def stage(source, work):
    text = source.read_text().replace("Vsony_first_inter_tail_tb", f"V{TOP}")
    text = change(text, "    uint64_t payload;", """    uint64_t payload;
    unsigned x;
    int mvd_dx, mvd_dy;
    std::array<unsigned, 7> skip_state{};""")
    text = change(text, '    check(bool(input), "incomplete native inter syntax or reconstruction reference");',
                  '    input >> test_case.x >> test_case.mvd_dx >> test_case.mvd_dy;\n'
                  '    for (auto& value : test_case.skip_state) input >> value;\n'
                  '    check(bool(input), "incomplete native inter syntax or reconstruction reference");')
    first = text.index("    void tick() {")
    last = text.index("    void start(", first)
    text = text[:first] + FEED + "\n" + text[last:]
    first = text.index("        dut.reset = 1;", text.index("    void start("))
    last = text.index("        dut.mb_valid = 1;", first)
    initial = text[first:last].removesuffix('        check(dut.mb_ready, "first native MB not ready");\n')
    text = text[:first] + """        if (sample.x == 0) {
            bytes_accepted = 0;
            send_pending = false;
            source_data = sample.tail;
""" + "".join("    " + line for line in initial.splitlines(keepends=True)) + """        } else {
            check(sample.x == 1 && source_data == sample.tail && !dut.event_ready && !dut.slice_complete,
                  "the next original macroblock must reuse the running slice");
        }
        prior_commits = dut.context_updates;
        check(dut.mb_ready && dut.macroblock_address == sample.x, "next native MB address or ready differs");
""" + text[last:]
    text = change(text, """        for (unsigned cycle = 0; !dut.result_valid && cycle < 400; ++cycle) {
            dut.update_ready = cycle % (gap + 1) == gap;
            tick();
        }
""", """        bool skip_seen = false;
        for (unsigned cycle = 0; !dut.result_valid && cycle < 400; ++cycle) {
            dut.update_ready = cycle % (gap + 1) == gap;
            drive_source(cycle, gap);
            dut.eval();
            if (dut.skip_commit) {
                const std::array<unsigned, 7> state = {dut.bits_read, dut.cod_range, dut.cod_offset, dut.skip_bin,
                                                      dut.skip_update_index, dut.skip_update_state, dut.skip_update_mps};
                check(!skip_seen && state == sample.skip_state, "source skip bin, neighbor context or arithmetic state differs");
                skip_seen = true;
            }
            tick();
        }
        check(skip_seen, "no live skip decision retired");
""")
    marker = "        for (unsigned cycle = 0; !dut.mvd_valid && cycle < 2000; ++cycle) {\n"
    text = change(text, marker, marker + "            drive_source(cycle, gap);\n")
    text = text.replace("int16_t(dut.mvd_x) == sample.mv_x && int16_t(dut.mvd_y) == sample.mv_y",
                        "int16_t(dut.mvd_x) == sample.mvd_dx && int16_t(dut.mvd_y) == sample.mvd_dy &&\n"
                        "              int16_t(dut.mv_x) == sample.mv_x && int16_t(dut.mv_y) == sample.mv_y")
    text = change(text, "dut.context_updates == 4,", "dut.context_updates == prior_commits + 4,")
    text = text.replace("dut.context_updates == sample.mvd_updates.size() + 4", "dut.context_updates == prior_commits + sample.mvd_updates.size() + 4")
    text = change(text, """        // In this single-reference slice-start case the derived predictor is
        // zero. The RTL wire, not the oracle vector, starts motion prediction.
""", "")
    text = change(text, "        unsigned tail = 0, blocks = 0, reconstructed = 0, tail_commits = 0;",
                  "        unsigned blocks = 0, reconstructed = 0, tail_commits = 0;")
    text = change(text, "        bool send_pending = false;\n", "")
    text = change(text, "reconstructed < 12 || !drained;", "reconstructed < 12 || (sample.x == 1 && !drained);")
    first = text.index("            dut.slice_finish = end_seen")
    last = text.index("            dut.fetch_ready =", first)
    text = text[:first] + "            dut.slice_finish = sample.x == 1 && end_seen && !drained;\n" + \
        "            drive_source(cycle, gap);\n" + text[last:]
    text = change(text, """            if (dut.slice_data_valid && dut.slice_data_ready) {
                tail += group;
                send_pending = false;
            }
""", "")
    text = change(text, "dut.tail_update_index == 399", "dut.tail_update_index == 399 + sample.x")
    text = change(text, "            if (dut.slice_complete) drained = true;",
                  '            if (dut.slice_complete) {\n'
                  '                check(sample.x == 1 && end_seen, "live source slice ended before the tested window");\n'
                  '                drained = true;\n'
                  '            }')
    text = change(text, "const int anchor_x = static_cast<int>(x) + floor_div(mv_x, units);",
                  "const int anchor_x = static_cast<int>(x + sample.x * (luma ? 16 : 8)) + floor_div(mv_x, units);")
    text = change(text, "header_seen && end_seen && tail == sample.tail.size() &&",
                  "header_seen && end_seen && (sample.x == 0 || bytes_accepted == source_data.size()) &&")
    text = change(text, "std::cout << sample.au << ' ' << sample.expected.size()",
                  "std::cout << sample.au << ' ' << sample.x << ' ' << sample.expected.size()")
    marker = '"native AU " + std::to_string(sample.au) + ": "'
    text = change(text, marker, '"native AU " + std::to_string(sample.au) + " macroblock " + std::to_string(sample.x) + ": "')
    target = work / f"{TOP}.cpp"
    target.write_text(text)
    return target
