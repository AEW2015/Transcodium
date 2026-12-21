"""Stage the isolated mixed L0/L1 B grid admission and original AU4 prefix driver."""

from replay_au4_packed_reference import change
from replay_au4_vcl3_sparse import driver as three_driver, raster as three_raster


ADMISSION = "avc_cabac_b_single_list_grid_admission.sv"
ENTROPY = "pb_b_intra_replay_top.sv"
START, LAST = 12000, 13806


def entropy(source):
    source = change(source, "sub_retire, grid_supported;", "sub_retire, grid_uses_l0, coded_l0_start;")
    source = change(source, """    assign grid_supported = !sub_error && single_active_l1 && unweighted && sub_types == 16'h2222 &&
                            sub_widths == 16'h8888 && sub_heights == 16'h8888 &&
                            sub_counts == 12'h249 && sub_modes == 12'h492;
    assign grid_start = sub_retire && grid_supported;""", """    avc_cabac_b_single_list_grid_admission grid_admission (
        .sub_retire, .sub_error, .unweighted, .single_active_l0, .single_active_l1,
        .sub_types, .sub_widths, .sub_heights, .sub_counts, .sub_modes, .grid_start, .grid_uses_l0
    );
    assign coded_l0_start = (rectangular_start && coded_uses_l0) || (grid_start && grid_uses_l0);""")
    for old, new in (
        ("active_list <= !(rectangular_start && coded_uses_l0);", "active_list <= !coded_l0_start;"),
        ("saved_reference <= rectangular_start && coded_uses_l0 ? slice_l0_handle : slice_l1_handle;",
         "saved_reference <= coded_l0_start ? slice_l0_handle : slice_l1_handle;"),
        ("if (rectangular_start && coded_uses_l0) begin", "if (coded_l0_start) begin"),
        ("raster_admission || (rectangular_start && coded_uses_l0)", "raster_admission || coded_l0_start"),
    ):
        source = change(source, old, new)
    return source


def driver(source):
    source = three_driver(source)
    source = change(source, "constexpr unsigned third_vcl_end = 11999;",
                    "constexpr unsigned fourth_vcl_start = 12000;\nconstexpr unsigned first_l0_grid = 13806;")
    source = change(source, "address == third_vcl_start; }", "address == third_vcl_start || address == fourth_vcl_start; }")
    source = change(source, "sample.x <= third_vcl_end && (sample.direction == 1 || sample.direction == 4)",
                    "sample.x <= first_l0_grid && (sample.direction == 1 || sample.direction == 4 || (sample.direction == 5 && sample.split_8x8 && sample.x == native_last))")
    source = change(source, "dut.sub_types == 0x2222", "dut.sub_types == 0x1111")
    source = change(source, 'dut.sub_modes == 0x492 && dut.sub_counts == 0x249, "B_L1_8x8 geometry differs"',
                    'dut.sub_modes == 0x249 && dut.sub_counts == 0x249, "B_L0_8x8 geometry differs"')
    source = change(source, "sample.x + 1 == third_vcl_start || sample.x == native_last",
                    "sample.x + 1 == third_vcl_start || sample.x + 1 == fourth_vcl_start")
    source = change(source, 'count == third_vcl_end + 1, "expected three complete original VCLs"',
                    'count == first_l0_grid + 1, "expected the original VCL4 prefix through the first L0 grid"')
    source = change(source, "        unsigned record, active, intra, long_term, whole, ref0;",
                    "        if (address == fourth_vcl_start) std::cout << \"PACKED_THIRD_CYCLES \" << dut.cycles() << '\\n';\n"
                    "        unsigned record, active, intra, long_term, whole, ref0;")
    source = change(source, "address + 1 != third_vcl_start && address + 1 < count",
                    "address + 1 != third_vcl_start && address + 1 != fourth_vcl_start")
    source = change(source, "    void save(const char* path) const { raster.save(path); }",
                    "    void save_prefix(const char* path, unsigned count) const { raster.save_prefix(path, count); }")
    source = change(source, "    dut.save(argv[7]);", "    dut.save_prefix(argv[7], count);")
    return change(source, 'check(matches_partitions(), "second partition motion or split direction differs");',
                  """check(matches_partitions(), "second partition motion or split direction differs");
        if (sample.split_8x8) {
            std::cout << "L0_GRID " << sample.x << ' ' << sub_commits << ' ' << commit << ' ' << dut.motion_reference;
            for (auto value : {dut.mv_x, dut.mv_y, dut.second_mv_x, dut.second_mv_y,
                               dut.third_mv_x, dut.third_mv_y, dut.fourth_mv_x, dut.fourth_mv_y})
                std::cout << ' ' << int16_t(value);
            std::cout << '\\n';
        }""")


def raster(source):
    source = three_raster(source)
    source = change(source, "rows_y = 800, rows_c = 400", "rows_y = 928, rows_c = 464")
    return change(source, "    void save(const char* file) const {", """    void save_prefix(const char* path, unsigned macroblocks) const {
        check(count == macroblocks * 384, "native prefix has unexpected reconstruction coverage");
        std::ofstream output(path, std::ios::binary | std::ios::trunc);
        check(bool(output), "cannot open native raster prefix");
        for (unsigned address = 0; address < macroblocks; ++address) {
            for (unsigned plane = 0; plane < 3; ++plane) {
                const unsigned block = plane ? 8 : 16;
                const unsigned stride = plane ? width_c : width_y;
                const unsigned x = address % 240 * block, y = address / 240 * block;
                const unsigned offset = plane ? luma_bytes + (plane - 1) * chroma_bytes : 0;
                for (unsigned row = 0; row < block; ++row) {
                    const unsigned index = offset + (y + row) * stride + x;
                    for (unsigned col = 0; col < block; ++col)
                        check(covered[index + col], "hole in the native macroblock prefix");
                    output.write(reinterpret_cast<const char*>(pixels.data() + index), block);
                }
            }
        }
        check(bool(output), "native raster prefix write failed");
    }

    void save(const char* file) const {""")
