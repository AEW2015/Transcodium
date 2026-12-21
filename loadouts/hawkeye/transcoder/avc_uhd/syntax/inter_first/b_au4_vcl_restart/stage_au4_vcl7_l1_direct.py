"""Opt-in original mixed-list AU4 route through the first raster L1 Direct."""

from probe_au4_vcl7_l1_direct import INTRA, LAST
from replay_au4_packed_reference import change
from replay_au4_vcl5_first_intra import witness_entropy
from replay_au4_vcl7_first_l1 import driver as first_l1_driver, raster as first_l1_raster, reference_aware_motion


def motion(source):
    source = reference_aware_motion(source)
    source = change(source, "    output logic out_error, out_split_8x16, out_split_16x8, out_split_8x8, out_inferred,",
                    "    output logic out_error, out_split_8x16, out_split_16x8, out_split_8x8, out_inferred, out_reference_l1,")
    source = change(source, "    logic raster_has_l0, raster_has_l1, raster_supported;",
                    "    logic raster_has_l0, raster_has_l1, raster_supported, selected_list_l1;")
    source = change(source, """    assign raster_supported = raster_has_l0 && !raster_has_l1 &&
                              (uniform_saved || {predictor_x, predictor_y} == 0);""",
                    """    assign selected_list_l1 = raster_saved ? raster_has_l1 : saved_list_l1;
    assign raster_supported = (raster_has_l0 ^ raster_has_l1) &&
                              (uniform_saved || {predictor_x, predictor_y} == 0);
    assign out_reference_l1 = parts[0].list_l1;""")
    if source.count(".list_l1 == saved_list_l1;") != 3:
        raise ValueError("sealed per-list motion filters changed")
    source = source.replace(".list_l1 == saved_list_l1;", ".list_l1 == selected_list_l1;")
    return change(source, "parts[0] <= {2'b11, saved_list_l1, 16'd0, zero_saved",
                  "parts[0] <= {2'b11, selected_list_l1, 16'd0, zero_saved")


def entropy(source):
    source = witness_entropy(source)
    source = change(source, "    logic retained_l0_valid;\n    logic [15:0] retained_l0_handle;",
                    """    logic retained_l0_valid, retained_l1_valid, resolved_reference_l1, raster_reference_valid;
    logic [15:0] retained_l0_handle, retained_l1_handle;""")
    source = change(source, """                              spatial_direct && direct_8x8_inference && unweighted && single_active_l0 &&
                              retained_l0_valid;""",
                    """                              spatial_direct && direct_8x8_inference && unweighted &&
                              ((single_active_l0 && retained_l0_valid) || (single_active_l1 && retained_l1_valid));
    assign raster_reference_valid = resolved_reference_l1 ? (single_active_l1 && retained_l1_valid) :
                                                            (single_active_l0 && retained_l0_valid);""")
    source = change(source, "coded_mvd_error || (mvd_valid && (!reference_valid ||",
                    "coded_mvd_error || (mvd_valid && (!(active_raster ? raster_reference_valid : reference_valid) ||")
    source = change(source, "    assign motion_reference = saved_reference;",
                    "    assign motion_reference = active_raster ? (resolved_reference_l1 ? retained_l1_handle : retained_l0_handle) : saved_reference;")
    source = change(source, "active_raster, retained_l0_valid} <= '0;", "active_raster, retained_l0_valid, retained_l1_valid} <= '0;")
    source = change(source, """                        retained_l0_handle <= slice_l0_handle;
                    end
                end else if (raster_admission) begin
                    active_list <= 0;
                    saved_reference <= retained_l0_handle;""",
                    """                        retained_l0_handle <= slice_l0_handle;
                    end else begin
                        retained_l1_valid <= 1;
                        retained_l1_handle <= slice_l1_handle;
                    end
                end else if (raster_admission) begin""")
    source = change(source, """                left_list <= active_list;
                left_reference <= saved_reference;""",
                    """                left_list <= active_raster ? resolved_reference_l1 : active_list;
                left_reference <= motion_reference;""")
    return change(source, ".out_error(coded_mvd_error), .out_inferred(inferred_coded),",
                  ".out_error(coded_mvd_error), .out_inferred(inferred_coded), .out_reference_l1(resolved_reference_l1),")


def driver(source):
    source = first_l1_driver(source)
    source = change(source, "first_l1_end = 27572;", f"l1_witness_end = {LAST};")
    source = change(source, "sample.x <= first_l1_end && (sample.direction == 1 || sample.direction == 2 || sample.direction == 4)",
                    "sample.x <= l1_witness_end && (sample.direction == 1 || sample.direction == 2 || sample.direction == 4)")
    source = source.replace("sample.direction == 4", "(sample.direction == 4 || sample.direction == 6)")
    source = source.replace("handles[sample.direction == 2 ? 1 : 0]", "handles[(sample.direction == 2 || sample.direction == 6) ? 1 : 0]")
    source = change(source, "dut.result_part_mode0 == sample.direction,", "dut.result_part_mode0 == (sample.direction == 6 ? 4 : sample.direction),")
    source = change(source, "dut.slice_l1_handle = handles[1];",
                    "dut.slice_l1_handle = sample.direction == 6 ? handles[1] ^ 0xffff : handles[1];")
    source = change(source, 'count == first_l1_end + 1, "expected the VCL7 prefix through the first coded L1 macroblock"',
                    'count == l1_witness_end + 1, "expected the native VCL7 L1 Direct and next-row checks"')
    source = change(source, "            if (sample.direction == 2)", "            if (sample.direction == 2 || sample.direction == 6)")
    source = change(source, "            if (address <= first_l1_end)", "            if (address <= l1_witness_end)")
    source = change(source, "check(argc == 11,", "check(argc == 12,")
    source = change(source, "    Predictor dut(count - 1, false);",
                    "    Predictor dut(count - 1, false);\n    const auto intra_case = read_intra(argv[11]);")
    source = change(source, "        unsigned record, active, intra, long_term, whole, ref0;",
                    """        if (address == intra_case.address) {
            dut.report_prefix("INTER_PREFIX", address);
            dut.load_intra_weights(intra_case);
            dut.finish_intra(intra_case, gap);
            dut.verify_committed_edges(intra_case);
            dut.report_prefix("INTRA_PREFIX", address + 1);
            continue;
        }
        const auto published = dut.intra_publication_matches();
        unsigned record, active, intra, long_term, whole, ref0;""")
    source = change(source, "            if (address <= l1_witness_end)",
                    """            if (address == intra_case.address + 1 || address == intra_case.address + 240) {
                const auto samples = dut.intra_publication_matches() - published;
                check(samples == 32, "original inter successor did not recover the intra edge");
                std::cout << "INTRA_READBACK " << address << ' ' << samples << '\\n';
            }
            if (address <= l1_witness_end)""")
    return source


def raster(source):
    return change(first_l1_raster(source), "rows_y = 1840, rows_c = 920", "rows_y = 1856, rows_c = 928")
