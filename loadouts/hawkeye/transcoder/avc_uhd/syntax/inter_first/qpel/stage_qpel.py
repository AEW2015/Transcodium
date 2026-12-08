"""Run the live split motion through quarter-pel prediction and reconstruction."""

from stage_mvd_replay import change


VIDEO_TOP = "sony_p_qpel_tb"

FETCH_MODEL = r"""
struct Footprint {
    int x, y;
    unsigned cols, rows;
};

struct PredictionFetches {
    std::array<Footprint, 2> regions{};

    unsigned count() const {
        return regions[0].cols * regions[0].rows + regions[1].cols * regions[1].rows;
    }

    std::array<int, 2> position(unsigned index) const {
        const unsigned first = regions[0].cols * regions[0].rows;
        const auto& region = regions[index >= first];
        if (index >= first) index -= first;
        return {region.x + static_cast<int>(index % region.cols), region.y + static_cast<int>(index / region.cols)};
    }
};

PredictionFetches fetch_model(const NativeCase& sample, unsigned plane, unsigned x, unsigned y) {
    const bool luma = plane == 0;
    const int units = luma ? 4 : 8;
    const unsigned mb_size = luma ? 16 : 8;
    const bool right = sample.x == 2 && x >= mb_size / 2;
    const int mv_x = right ? sample.right_mv_x : sample.mv_x;
    const int mv_y = right ? sample.right_mv_y : sample.mv_y;
    const int dx = floor_div(mv_x, units), dy = floor_div(mv_y, units);
    const int fx = mv_x - dx * units, fy = mv_y - dy * units;
    const int anchor_x = static_cast<int>(x + mb_size * sample.x) + dx;
    const int anchor_y = static_cast<int>(y) + dy;
    PredictionFetches fetches;
    if (!luma) {
        const unsigned size = fx || fy ? 2 : 1;
        fetches.regions[0] = {anchor_x, anchor_y, size, size};
        return fetches;
    }
    const auto half = [=](int hx, int hy) -> Footprint {
        const bool horizontal = hx % 2, vertical = hy % 2;
        return {anchor_x + hx / 2 - 2 * horizontal, anchor_y + hy / 2 - 2 * vertical,
                horizontal ? 6u : 1u, vertical ? 6u : 1u};
    };
    if ((fx % 2) && (fy % 2)) {
        fetches.regions = {half(1, fy == 3 ? 2 : 0), half(fx == 3 ? 2 : 0, 1)};
    } else {
        fetches.regions[0] = half(fx / 2, fy / 2);
        if ((fx % 2) || (fy % 2)) fetches.regions[1] = half((fx + 1) / 2, (fy + 1) / 2);
    }
    return fetches;
}

"""


def stage_top(source, work):
    text = source.read_text().replace("sony_p_split_tb", VIDEO_TOP, 1)
    text = change(text, "avc_uhd_inter_first_predict predictor", "avc_uhd_inter_partition_qpel_predict predictor")
    marker = ".mv_x_qpel(mv_x), .mv_y_qpel(mv_y),"
    text = change(text, marker, marker + "\n        .split_8x16(mvd_split_8x16), .right_mv_x_qpel(right_mv_x), .right_mv_y_qpel(right_mv_y),")
    path = work / f"{VIDEO_TOP}.sv"
    path.write_text(text)
    return path


def stage_driver(source, work):
    text = source.read_text().replace("Vsony_p_split_tb", f"V{VIDEO_TOP}")
    text = change(text, "class Predictor {", FETCH_MODEL + "class Predictor {")
    text = change(text, "        if (sample.x == 2) return;\n", "")
    text = change(text, "        if (sample.x == 2) return {};\n", "")
    text = change(text, "        const int mv_x = sample.mv_x, mv_y = sample.mv_y;\n", "")
    text = change(text, "end_seen = false;", "end_seen = false, drained = false;")
    text = change(text, "reconstructed < 12;", "reconstructed < 12 || (sample.x == 2 && !drained);")
    marker = "            drive_source(cycle, gap);\n            dut.fetch_ready"
    text = change(text, marker, "            dut.slice_finish = sample.x == 2 && end_seen && !drained;\n" + marker)
    text = change(text, '            check(!dut.slice_complete, "live source slice ended before the split-motion proof");\n',
                  '            if (dut.slice_complete) {\n'
                  '                check(sample.x == 2 && end_seen, "live source slice ended before the proof boundary");\n'
                  '                drained = true;\n'
                  '            }\n')
    text = change(text, "dut.tail_update_index == 399 + sample.x", "dut.tail_update_index == 399 + (sample.x != 0)")
    first = text.index("            const bool luma = plane == 0;")
    last = text.index("                const unsigned source_x =", first)
    text = text[:first] + """            const auto model = fetch_model(sample, plane, x, y);
            if (dut.fetch_valid && dut.fetch_ready) {
                check(!pending && tap < model.count(), "predictor requested an extra tap or multiple outstanding reads");
                const auto [tap_x, tap_y] = model.position(tap);
""" + text[last:]
    text = change(text, "tap == taps * taps", "tap == model.count()")
    text = change(text, "header_seen && end_seen &&", "header_seen && end_seen && (sample.x != 2 || bytes_accepted == source_data.size()) &&")
    text = change(text, "(sample.x == 2 ? 0 : sample.expected.size())", "sample.expected.size()")
    path = work / f"{VIDEO_TOP}.cpp"
    path.write_text(text)
    return path
