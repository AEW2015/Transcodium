"""Connect the embedded intra workers to the sealed raster replay's live CABAC bus."""

from stage_mvd_replay import change


INTRA_OUTPUTS = """    output logic intra_transform, intra_modes_valid, intra_header, intra_block, intra_end,
    output logic intra_block_coded, intra_block_last, intra_end_bit, intra_error,
    output logic [63:0] intra_modes, intra_block_significant,
    output logic [1:0] intra_chroma_mode, intra_chroma_pattern,
    output logic [3:0] intra_luma_pattern, intra_block_index,
    output logic [5:0] intra_qp,
    output logic signed [6:0] intra_delta,
    output logic [1023:0] intra_block_levels,
"""

INTRA_CONNECTIONS = """        .intra_transform, .intra_modes_valid, .intra_header, .intra_block, .intra_end,
        .intra_block_coded, .intra_block_last, .intra_end_bit, .intra_error,
        .intra_modes, .intra_block_significant, .intra_chroma_mode, .intra_chroma_pattern,
        .intra_luma_pattern, .intra_block_index, .intra_qp, .intra_delta, .intra_block_levels,
"""

EDGE_OUTPUTS = """    output logic above_available, west_available, above_right_available,
    output logic [127:0] above_luma, west_luma,
    output logic [63:0] above_right_luma, above_cb, above_cr, west_cb, west_cr,
    output logic [7:0] corner_luma, corner_cb, corner_cr,
"""

EDGE_CONNECTIONS = """        .above_available, .west_available, .above_right_available,
        .above_luma, .west_luma, .above_right_luma, .above_cb, .above_cr, .west_cb, .west_cr,
        .corner_luma, .corner_cb, .corner_cr
"""

JOIN = """    logic intra_start, intra_active, intra_ready;
    logic intra_lookup_valid, intra_update_valid, intra_update_mps, intra_cmd_valid, intra_cmd_mps, intra_rsp_ready;
    logic [8:0] intra_lookup_index, intra_update_index;
    logic [5:0] intra_update_state, intra_cmd_state;
    logic [1:0] intra_cmd_mode;

    assign intra_start = result_valid && type_result_ready && result_intra &&
                         unused_intra_type == 0 && !result_error && intra_ready;
    avc_cabac_p_intra8_handoff intra_handoff (
        .clk, .rst, .start_valid(intra_start), .start_ready(intra_ready), .active(intra_active),
        .mb_address(macroblock_address), .left_available, .top_available, .left_transform_8x8, .top_transform_8x8,
        .left_luma_right_edge, .top_luma_bottom_edge, .left_chroma_pattern, .top_chroma_pattern,
        .left_chroma_dc_coded, .top_chroma_dc_coded, .left_chroma_ac_coded, .top_chroma_ac_coded,
        .previous_qp, .previous_qp_delta_nonzero,
        .lookup_valid(intra_lookup_valid), .lookup_index(intra_lookup_index), .context_valid, .context_state, .context_mps,
        .update_valid(intra_update_valid), .update_ready, .update_index(intra_update_index),
        .update_state(intra_update_state), .update_mps(intra_update_mps),
        .cmd_valid(intra_cmd_valid), .cmd_ready(intra_active && cmd_ready), .cmd_mode(intra_cmd_mode),
        .cmd_state(intra_cmd_state), .cmd_mps(intra_cmd_mps), .rsp_valid(intra_active && rsp_valid),
        .rsp_ready(intra_rsp_ready), .rsp_bin, .rsp_context_valid, .rsp_error, .rsp_state, .rsp_mps,
        .transform_valid(intra_transform), .modes_valid(intra_modes_valid), .luma_modes(intra_modes),
        .chroma_mode(intra_chroma_mode), .header_valid(intra_header), .header_ready(intra_header_ready),
        .luma_pattern(intra_luma_pattern), .chroma_pattern(intra_chroma_pattern), .qp(intra_qp), .qp_delta(intra_delta),
        .block_valid(intra_block), .block_ready(intra_block_ready), .block_index(intra_block_index),
        .block_coded(intra_block_coded), .block_significant(intra_block_significant),
        .block_levels(intra_block_levels), .block_last(intra_block_last),
        .end_valid(intra_end), .end_ready(intra_end_ready), .end_of_slice(intra_end_bit), .end_error(intra_error)
    );

"""

PIXELS = """    logic intra_recon_start_ready;
    avc_uhd_raster_pixel_edges edge_store (
        .clk, .reset, .begin_mb(mb_valid && mb_ready), .mb_x(macroblock_x), .mb_y(macroblock_y),
        .pixel_valid(recon_valid && recon_ready && !recon_error), .pixel_index(recon_index), .pixels(recon_pixels),
""" + EDGE_CONNECTIONS + """    );

    avc_uhd_p_intra8_reconstruct intra_reconstruct (
        .clk, .reset, .start_valid(intra_header && header_ready), .start_ready(intra_recon_start_ready),
        .luma_modes(intra_modes), .chroma_mode(intra_chroma_mode), .chroma_pattern(intra_chroma_pattern),
        .qp(intra_qp), .weights(intra_weights),
        .coefficient_valid(intra_block && block_ready), .coefficient_index(intra_block_index),
        .coefficient_levels(intra_block_levels), .end_valid(intra_end && end_ready), .end_error(intra_error),
        .out_valid(intra_pixels_valid), .out_ready(recon_ready), .out_index(intra_pixels_index),
        .out_pixels(intra_pixels), .out_error(intra_pixels_error),
""" + EDGE_CONNECTIONS + """    );

"""


def stage_entropy(path):
    source = path.read_text()
    marker = "    output logic [15:0] macroblock_address,\n"
    source = change(source, marker, marker + INTRA_OUTPUTS +
                    "    input logic intra_header_ready, intra_block_ready, intra_end_ready,\n")
    source = change(source, "    assign dispatch_enabled = ", JOIN + "    assign dispatch_enabled = !intra_active && ")
    for item in ("lookup_valid", "lookup_index", "cmd_valid", "cmd_mode", "cmd_state", "cmd_mps", "rsp_ready",
                 "update_valid", "update_index", "update_state", "update_mps"):
        marker = f"    assign {item} = tail_active ?"
        source = change(source, marker, f"    assign {item} = intra_active ? intra_{item} : tail_active ?")
    path.write_text(source)


def stage_top(path):
    source = path.read_text()
    marker = "    output logic [15:0] macroblock_address,\n"
    source = change(source, marker, marker + INTRA_OUTPUTS + EDGE_OUTPUTS +
                    """    input logic [511:0] intra_weights,
    output logic result_intra, intra_pixels_valid, intra_pixels_error,
    output logic [2:0] intra_pixels_index,
    output logic [511:0] intra_pixels,
""")
    marker = "    pb_p_raster_replay_top entropy ("
    source = change(source, marker, PIXELS + marker)
    marker = "        .clk, .rst(reset), .event_valid,"
    source = change(source, marker, INTRA_CONNECTIONS +
                    "        .intra_header_ready(header_ready && intra_recon_start_ready), .intra_block_ready(block_ready),\n"
                    "        .intra_end_ready(end_ready),\n" + marker)
    source = change(source, ".result_error, .result_intra(),", ".result_error, .result_intra,")
    path.write_text(source)


def stage_driver(path, driver):
    source = path.read_text()
    source = change(source, "class Predictor {", driver.read_text() + "\nclass Predictor {")
    marker = "        return {fetches, clamps, tail_commits, header_stalls, block_stalls, end_stalls, pixel_stalls};\n    }\n"
    source = change(source, marker, marker + '\n#include "p_intra_predict.inc"\n')
    source = change(source, "check(argc == 4,", "check(argc == 5,")
    source = change(source, "    NativeCase sample;\n",
                    "    const IntraCase intra = read_intra(argv[4]);\n    dut.load_intra_weights(intra);\n    NativeCase sample;\n")
    marker = '    check(input.eof(), "unexpected trailing native CABAC data");\n'
    source = change(source, marker, marker + "    dut.finish_intra(intra, gap);\n")
    path.write_text(source)
