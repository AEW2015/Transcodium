"""Assert the inherited L1 surface and the absence of Direct MVD syntax."""

from stage_b_direct import TOP
from stage_mvd_replay import change


def stage(source, work):
    text = source.read_text().replace("Vsony_inter_toprow_tb", f"V{TOP}")
    text = change(text, "    std::array<unsigned, 7> skip_state{};", """    std::array<unsigned, 7> skip_state{};
    unsigned cbp_context, skip_and_type_commits;
    bool spatial_direct, direct_8x8_inference, unweighted, single_active_l1, colocated_intra;""")
    marker = "    for (auto& value : test_case.skip_state) input >> value;\n"
    text = change(text, marker, marker + """    input >> test_case.cbp_context >> test_case.skip_and_type_commits >> test_case.spatial_direct
          >> test_case.direct_8x8_inference >> test_case.unweighted >> test_case.single_active_l1 >> test_case.colocated_intra;
""")
    marker = "        prior_commits = dut.context_updates;\n"
    text = change(text, marker, """        // The second macroblock must use its retained neighbor's surface even
        // when the live slice-reference input is driven to a different handle.
        dut.slice_l1_handle = sample.x == 0 ? handle : (handle ^ 0xffff);
        dut.spatial_direct = sample.spatial_direct;
        dut.direct_8x8_inference = sample.direct_8x8_inference;
        dut.unweighted = sample.unweighted;
        dut.single_active_l1 = sample.single_active_l1;
        dut.colocated_intra = sample.colocated_intra;
        dut.eval();
""" + marker)
    text = change(text, "dut.context_updates == prior_commits + 4,",
                  "dut.context_updates == prior_commits + sample.skip_and_type_commits,")
    text = text.replace("prior_commits + sample.mvd_updates.size() + 4", "prior_commits + sample.mvd_updates.size() + sample.skip_and_type_commits")
    marker = "\n        check(dut.mvd_valid && !dut.mvd_error && int16_t(dut.mvd_x)"
    text = change(text, marker, """
        check(dut.mvd_valid && dut.motion_inferred == (sample.direction == 4) && dut.motion_reference == handle,
              "motion syntax selection or inherited L1 surface differs");""" + marker)
    text = change(text, """            check(dut.mvd_valid && !dut.mvd_error && int16_t(dut.mvd_x) == sample.mv_x &&
                  int16_t(dut.mvd_y) == sample.mv_y && dut.bits_read == sample.mvd_bits,
                  "MVD output changed under backpressure");""", """            check(dut.mvd_valid && !dut.mvd_error && dut.motion_inferred == (sample.direction == 4) &&
                  dut.motion_reference == handle && int16_t(dut.mvd_x) == sample.mvd_dx &&
                  int16_t(dut.mvd_y) == sample.mvd_dy && int16_t(dut.mv_x) == sample.mv_x &&
                  int16_t(dut.mv_y) == sample.mv_y && dut.bits_read == sample.mvd_bits &&
                  dut.cod_range == sample.mvd_range && dut.cod_offset == sample.mvd_offset,
                  "motion, reference or CABAC state changed under backpressure");""")
    text = change(text, "dut.tail_update_index == (sample.cbp >> 4 ? 81 : 77)", "dut.tail_update_index == sample.cbp_context")
    path = work / f"{TOP}.cpp"
    path.write_text(text)
    return path
