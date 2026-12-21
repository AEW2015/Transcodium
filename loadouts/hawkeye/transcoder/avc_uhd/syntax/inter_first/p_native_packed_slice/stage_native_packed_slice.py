"""Connect the native raster entropy controller to the packed inter path."""

from stage_mvd_replay import change


def stage_top(path):
    source = path.read_text()
    source = change(source, "    input logic [7:0] fetch_response_pixel,\n", "    input logic [255:0] fetch_response_data,\n")
    source = change(source, "    output logic [7:0] out_pixel,\n", "    output logic [3:0][7:0] out_pixels,\n")
    source = change(source, "    logic predictor_ready, recon_start_ready;\n", """    logic predictor_ready, recon_start_ready, packed_valid;
    logic [1:0] packed_shape;
    assign packed_shape = mvd_split_8x8 ? 2'd3 : mvd_split_16x8 ? 2'd2 : {1'b0, mvd_split_8x16};
    assign out_valid = packed_valid && recon_prediction_ready;
""")
    begin = source.index("    avc_uhd_inter_p_grid_predict predictor (")
    end = source.index("    avc_uhd_inter_transform8_reconstruct reconstruct (", begin)
    source = source[:begin] + """    avc_uhd_inter_p_packed_predict predictor (
        .clk, .reset, .invalidate_valid(1'b0), .invalidate_ready(),
        .start_valid(accept_mvd && mvd_valid && !mvd_error && recon_start_ready), .start_ready(predictor_ready),
        .reference_handle(16'h3124), .origin_x({macroblock_x, 4'b0}), .origin_y({macroblock_y, 4'b0}),
        .partition_shape(packed_shape), .motion_x_qpel({fourth_mv_x, third_mv_x, right_mv_x, mv_x}),
        .motion_y_qpel({fourth_mv_y, third_mv_y, right_mv_y, mv_y}),
        .fetch_valid, .fetch_ready, .fetch_handle, .fetch_plane, .fetch_x, .fetch_y,
        .fetch_response_valid, .fetch_response_ready, .fetch_response_data, .fetch_response_error,
        .out_valid(packed_valid), .out_ready(out_ready && recon_prediction_ready),
        .out_plane, .out_x, .out_y, .out_pixels, .out_last, .out_error
    );
""" + source[end:]
    source = change(source, "    avc_uhd_inter_transform8_reconstruct reconstruct (",
                    "    avc_uhd_inter_packed_reconstruct_worker reconstruct (")
    source = change(source, ".prediction_y(out_y), .prediction_pixel(out_pixel),",
                    ".prediction_y(out_y), .prediction_pixels(out_pixels),")
    path.write_text(source)


def stage_driver(work, rows):
    path = work / "sony_p_raster_tb.cpp"
    source = path.read_text()
    source = change(source, """int floor_div(int value, int unit) {
    return value >= 0 ? value / unit : -((-value + unit - 1) / unit);
}

""", "")
    begin = source.index("struct Footprint {")
    end = source.index("struct IntraCase {", begin)
    source = source[:begin] + source[end:]
    source = change(source, "unsigned deliver_at = 0, fetches = 0, clamps = 0, tap = 0, pos = 0;",
                    "unsigned deliver_at = 0, fetches = 0, pos = 0;")
    source = change(source, "        uint8_t response_sample = 0;\n", "")
    source = change(source, "            dut.fetch_response_pixel = response_sample;\n", "")
    begin = source.index("            const auto model = fetch_model(sample, plane, x, y);")
    end = source.index("            tick();\n        }\n        check(blocks", begin)
    source = source[:begin] + """            if (dut.fetch_response_valid && dut.fetch_response_ready) {
                check(pending, "unexpected reference response retirement");
                pending = false;
            }
            if (dut.fetch_valid && dut.fetch_ready) {
                const unsigned read_plane = dut.fetch_plane;
                const unsigned read_x = dut.fetch_x, read_y = dut.fetch_y;
                check(!pending && dut.fetch_handle == handle && read_plane < width.size() &&
                      read_x % 32 == 0 && read_x + 32 <= width[read_plane] && read_y < height[read_plane],
                      "invalid ordered, aligned reference request");
                const unsigned address = offset[read_plane] + read_y * width[read_plane] + read_x;
                for (unsigned word = 0; word < 8; ++word) {
                    dut.fetch_response_data[word] = 0;
                    for (unsigned byte = 0; byte < 4; ++byte)
                        dut.fetch_response_data[word] |= uint32_t(reference[address + word * 4 + byte]) << (8 * byte);
                }
                deliver_at = cycle + 1 + (gap ? fetches % (gap + 1) : 0);
                pending = true;
                ++fetches;
            }
            if (dut.out_valid) {
                check(!dut.out_error && dut.out_plane == plane && dut.out_x == x && dut.out_y == y &&
                      dut.out_last == (pos + 4 == expected.size()), "packed output position or final marker differs");
                for (unsigned lane = 0; lane < 4; ++lane) {
                    const auto actual = uint8_t(dut.out_pixels >> (8 * lane));
                    if (actual != expected[pos + lane])
                        throw std::runtime_error("stock pre-residual prediction differs at sample " + std::to_string(pos + lane));
                }
                if (dut.out_ready) pos += 4;
            }
""" + source[end:]
    source = change(source, "        return {fetches, clamps, tail_commits,",
                    "        check(!pending, \"reference beat survived macroblock retirement\");\n"
                    "        return {fetches, fetches * 32, tail_commits,")
    path.write_text(source)

    raster = work / "picture_raster.inc"
    source = raster.read_text()
    source = change(source, '        check(sample_count == pixels.size(), "incomplete full-picture I420 reconstruction");\n',
                    f'        check(sample_count == {rows * 240 * 384}, "incomplete slice I420 reconstruction");\n')
    source = change(source, "        file.write(reinterpret_cast<const char*>(pixels.data()), pixels.size());\n",
                    f"        constexpr std::array<unsigned, 3> rows{{{16 * rows}, {8 * rows}, {8 * rows}}};\n"
                    "        for (unsigned plane = 0; plane < rows.size(); ++plane)\n"
                    "            file.write(reinterpret_cast<const char*>(pixels.data() + offset[plane]), rows[plane] * width[plane]);\n")
    raster.write_text(source)
