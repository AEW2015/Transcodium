"""Verify both 8x16 motion records after two exact reconstructed P macroblocks."""

from stage_mvd_replay import change
from stage_p_split import TOP


def stage(source, work):
    text = source.read_text().replace("Vsony_inter_toprow_tb", f"V{TOP}")
    marker = "    int mvd_dx, mvd_dy;"
    text = change(text, marker, marker + "\n    int right_dx, right_dy, right_mv_x, right_mv_y;")
    marker = "    for (auto& value : test_case.skip_state) input >> value;\n"
    text = change(text, marker, marker + "    input >> test_case.right_dx >> test_case.right_dy >> test_case.right_mv_x >> test_case.right_mv_y;\n")
    text = change(text, "tail_bytes < 16", "tail_bytes < 64")
    text = change(text, "check(sample.x == 1 && source_data == sample.tail", "check(sample.x <= 2 && source_data == sample.tail")
    marker = "        check(dut.bits_read == sample.mvd_bits && dut.cod_range == sample.mvd_range &&\n"
    text = change(text, marker, """        const auto right_partition_matches = [&]() {
            return dut.mvd_split_8x16 == (sample.x == 2) && int16_t(dut.right_mvd_x) == sample.right_dx &&
                   int16_t(dut.right_mvd_y) == sample.right_dy && int16_t(dut.right_mv_x) == sample.right_mv_x &&
                   int16_t(dut.right_mv_y) == sample.right_mv_y;
        };
        check(right_partition_matches(), "right partition motion or split flag differs");
""" + marker)
    text = change(text, """            check(dut.mvd_valid && !dut.mvd_error && int16_t(dut.mvd_x) == sample.mv_x &&
                  int16_t(dut.mvd_y) == sample.mv_y && dut.bits_read == sample.mvd_bits,
                  "MVD output changed under backpressure");""", """            check(dut.mvd_valid && !dut.mvd_error && right_partition_matches() &&
                  int16_t(dut.mvd_x) == sample.mvd_dx && int16_t(dut.mvd_y) == sample.mvd_dy &&
                  int16_t(dut.mv_x) == sample.mv_x && int16_t(dut.mv_y) == sample.mv_y &&
                  dut.bits_read == sample.mvd_bits && dut.cod_range == sample.mvd_range && dut.cod_offset == sample.mvd_offset,
                  "motion output or CABAC state changed under backpressure");""")
    text = change(text, "        dut.accept_mvd = 1;\n", "        if (sample.x == 2) return;\n        dut.accept_mvd = 1;\n")
    text = change(text, "        start(sample, gap);\n", "        start(sample, gap);\n        if (sample.x == 2) return {};\n")
    text = change(text, "end_seen = false, drained = false;", "end_seen = false;")
    text = change(text, "reconstructed < 12 || (sample.x == 1 && !drained)", "reconstructed < 12")
    text = change(text, "            dut.slice_finish = sample.x == 1 && end_seen && !drained;\n", "")
    text = change(text, """            if (dut.slice_complete) {
                check(sample.x == 1 && end_seen, "live source slice ended before the tested window");
                drained = true;
            }
""", '            check(!dut.slice_complete, "live source slice ended before the split-motion proof");\n')
    text = change(text, "header_seen && end_seen && (sample.x == 0 || bytes_accepted == source_data.size()) &&",
                  "header_seen && end_seen &&")
    text = change(text, "sample.x << ' ' << sample.expected.size()",
                  "sample.x << ' ' << (sample.x == 2 ? 0 : sample.expected.size())")
    target = work / f"{TOP}.cpp"
    target.write_text(text)
    return target
