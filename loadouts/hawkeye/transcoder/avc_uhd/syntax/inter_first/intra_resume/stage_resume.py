"""Retain live raster state when an embedded I_8x8 returns to P macroblocks."""


from pathlib import Path

from stage_mvd_replay import change


def stage_edges(path, work):
    source = path.read_text()
    source = change(source, "    input  logic         pixel_valid,\n",
                    "    input  logic         pixel_valid, intra_full_chroma,\n")
    source = change(source, "pixel_valid && pixel_index == 11;",
                    "pixel_valid && (intra_full_chroma ? pixel_index == 5 : pixel_index == 11);")
    marker = "            if (pixel_valid) begin\n"
    source = change(source, marker, """            if (pixel_valid && intra_full_chroma) begin
                if (pixel_index == 4) begin
                    bottom.cb <= pixels[448+:64];
                    for (int row = 0; row < 8; row++) right_edge.cb[8*row+:8] <= pixels[8*(8*row+7)+:8];
                end else begin
                    bottom.cr <= pixels[448+:64];
                    for (int row = 0; row < 8; row++) right_edge.cr[8*row+:8] <= pixels[8*(8*row+7)+:8];
                end
            end else if (pixel_valid) begin
""")
    result = work / path.name
    result.write_text(source)
    return result


def stage_motion(path, work):
    source = path.read_text()
    source = change(source, "new_slice, commit_macroblock,", "new_slice, commit_macroblock, commit_intra_macroblock,")
    source = change(source, "        logic available;\n", "        logic present, available;\n")
    source = change(source, "    logic c_available;\n", "    logic c_present, c_available;\n")
    source = change(source, "assign {c_available, unused_diagonal_mvd, c_mv_x, c_mv_y}",
                    "assign {c_present, c_available, unused_diagonal_mvd, c_mv_x, c_mv_y}")
    source = change(source, "c_candidate.available ? c_candidate", "c_candidate.present ? c_candidate")
    source = change(source, """if (out_skipped && (!a.available || !b.available || (a.mv_x == 0 && a.mv_y == 0) ||
                           (b.mv_x == 0 && b.mv_y == 0))) begin""",
                    """if (out_skipped && (!a.present || !b.present ||
                           (a.available && a.mv_x == 0 && a.mv_y == 0) ||
                           (b.available && b.mv_x == 0 && b.mv_y == 0))) begin""")
    source = change(source, """        end else begin
            {predictor_x, predictor_y} = {c_mv_x, c_mv_y};
        end""", """        end else if (c_present) begin
            {predictor_x, predictor_y} = {c_mv_x, c_mv_y};
        end else begin
            {predictor_x, predictor_y} = '0;
        end""")
    source = change(source, "            if (commit_macroblock) begin", "            if (commit_macroblock || commit_intra_macroblock) begin")
    source = change(source, """                    bottom_bank[mb_x][cell_id] <= parts[part_at(cell_id >= 2, 1'b1)];
                    left_edge[cell_id] <= parts[part_at(1'b1, cell_id >= 2)];""",
                    """                    // Intra is physically present in this slice but has no L0 motion.
                    bottom_bank[mb_x][cell_id] <= commit_intra_macroblock ? {2'b10, 48'd0} :
                        parts[part_at(cell_id >= 2, 1'b1)];
                    left_edge[cell_id] <= commit_intra_macroblock ? {2'b10, 48'd0} : parts[part_at(1'b1, cell_id >= 2)];""")
    source = change(source, "parts[0] <= {1'b1, 8'd0", "parts[0] <= {2'b11, 8'd0")
    source = change(source, "parts[partition] <= {1'b1, magnitude", "parts[partition] <= {2'b11, magnitude")
    result = work / path.name
    result.write_text(source)
    return result


def stage_entropy(path):
    source = path.read_text()
    marker = "    logic actual_mb_ready, dispatch_enabled;\n"
    source = change(source, marker, marker + "    logic commit_intra;\n"
                    "    assign commit_intra = intra_end && intra_end_ready && !intra_error && !intra_end_bit;\n")
    source = change(source, """        .header_valid(header_valid && header_ready), .luma_right({luma_pattern[3], luma_pattern[1]}),
        .luma_bottom(luma_pattern[3:2]), .chroma_pattern, .qp,
        .qp_delta_nonzero(qp_delta != 0), .transform_8x8,
        .coefficient_valid(block_valid && block_ready), .coefficient_index(block_index), .coefficient_coded(block_coded),
        .commit_mb(end_valid && end_ready && !end_error && !end_of_slice),""",
                    """        .header_valid((intra_header && intra_header_ready) || (header_valid && header_ready)),
        .luma_right(intra_active ? {intra_luma_pattern[3], intra_luma_pattern[1]} : {luma_pattern[3], luma_pattern[1]}),
        .luma_bottom(intra_active ? intra_luma_pattern[3:2] : luma_pattern[3:2]),
        .chroma_pattern(intra_active ? intra_chroma_pattern : chroma_pattern), .qp(intra_active ? intra_qp : qp),
        .qp_delta_nonzero((intra_active ? intra_delta : qp_delta) != 0), .transform_8x8(intra_active || transform_8x8),
        .coefficient_valid((intra_block && intra_block_ready) || (block_valid && block_ready)),
        .coefficient_index(intra_active ? intra_block_index : block_index),
        .coefficient_coded(intra_active ? intra_block_coded : block_coded),
        .commit_mb(commit_intra || (end_valid && end_ready && !end_error && !end_of_slice)),""")
    marker = "        .commit_macroblock(end_valid && end_ready && !end_error && !end_of_slice),\n"
    source = change(source, marker, marker + "        .commit_intra_macroblock(commit_intra),\n")
    path.write_text(source)


def stage_top(path):
    source = path.read_text()
    source = change(source, "    logic intra_recon_start_ready;",
                    "    logic intra_recon_start_ready, entropy_mb_ready;\n"
                    "    assign mb_ready = entropy_mb_ready && intra_recon_start_ready;")
    source = change(source, ".slice_qpy, .mb_valid, .mb_ready,",
                    ".slice_qpy, .mb_valid(mb_valid && intra_recon_start_ready), .mb_ready(entropy_mb_ready),")
    source = change(source, "        .pixel_valid(recon_valid && recon_ready && !recon_error), .pixel_index(recon_index), .pixels(recon_pixels),\n",
                    """        .pixel_valid(recon_ready && ((intra_pixels_valid && !intra_pixels_error) || (recon_valid && !recon_error))),
        .intra_full_chroma(intra_pixels_valid && intra_pixels_index >= 4),
        .pixel_index(intra_pixels_valid ? {1'b0, intra_pixels_index} : recon_index),
        .pixels(intra_pixels_valid ? intra_pixels : recon_pixels),
""")
    path.write_text(source)


def stage_driver(path, handoff_addr):
    top = path / "sony_p_raster_tb.cpp"
    source = top.read_text()
    marker = "    std::vector<uint8_t> source_data;"
    source = change(source, marker, marker + "\n    const IntraCase* intra_replay = nullptr;\n    unsigned publication_matches = 0;")
    marker = "        start(sample, gap);\n"
    source = change(source, marker, marker + "        verify_intra_publication(sample.x);\n")
    marker = '    check(input.eof(), "unexpected trailing native CABAC data");\n'
    source = change(source, marker, marker +
                    '    check(dut.intra_publication_matches() == (sample.x >= intra.address + 240 ? 64 : 32),\n'
                    '          "intra pixels were not published to all subsequent edge reads");\n')
    marker = "    while (read_case(input, sample)) {\n"
    source = change(source, marker, marker + f"        if (sample.x == {handoff_addr + 1}) dut.finish_intra(intra, gap);\n")
    top.write_text(change(source, "    dut.finish_intra(intra, gap);\n    return 0;",
                          "    return 0;"))

    include = path / "p_intra_predict.inc"
    source = include.read_text()
    marker = "    void load_intra_weights(const IntraCase& test) {\n"
    source = change(source, marker, marker + "        intra_replay = &test;\n")
    source = change(source, "bool saw_end = false, drained = false;", "bool saw_end = false;")
    source = change(source, "outputs != 6 || !drained", "outputs != 6")
    source = change(source, "            dut.slice_finish = saw_end && !drained;\n", "")
    source = change(source, "            if (dut.slice_complete) drained = true;\n",
                    "            check(!dut.event_ready && !dut.slice_complete, \"intra reset or drained the active slice\");\n")
    source = change(source, "!dut.slice_error && bytes_accepted == source_data.size()",
                    "!dut.slice_error && dut.macroblock_address == test.address + 1")
    validation = Path(__file__).with_name("verify_intra_publication.inc").read_text()
    include.write_text(source + "\n" + validation)


def widen_checkpoints(work):
    # The observation counters are independent of the CABAC decoder state.
    for filename in ("pb_p_raster_replay_top.sv", "sony_p_raster_tb.sv"):
        path = work / filename
        space = "  " if filename.startswith("pb_") else " "
        source = path.read_text()
        for counter in ("bits_read", "context_updates"):
            source = change(source, f"output logic [15:0]{space}{counter},", f"output logic [31:0]{space}{counter},")
        path.write_text(source)
    path = work / "sony_p_raster_tb.cpp"
    path.write_text(change(path.read_text(), "tail_bytes < 8192", "tail_bytes < 131072"))
