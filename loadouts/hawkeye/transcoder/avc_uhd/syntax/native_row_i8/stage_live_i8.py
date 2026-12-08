"""Stage a counted native CABAC transaction with both-edge live prediction."""

from stage_row_cross import change


def pixels(path):
    source = path.read_text().replace("avc_uhd_i_pair_reconstruct", "avc_uhd_i_live_i8_reconstruct", 1)
    source = change(source, "    input logic header_valid,", """    input logic header_valid,
    input logic header_top_available, header_top_right_available, header_top_left_available,
    input logic [255:0] header_top_pixels,
    input logic [63:0] header_top_right_y,
    input logic [23:0] header_top_left_pixels,""")
    source = change(source, "new_mb, supported_modes, failed,", "new_mb, failed,")
    source = change(source, """    logic [1:0] saved_i16_mode, saved_chroma_mode;
    logic [127:0] left_y, saved_left_y;
    logic [63:0] left_chroma[2], saved_left_chroma[2];""", """    logic [127:0] left_y;
    logic [63:0] left_chroma[2];
    logic use_left, predictions_ready, prediction_y_ready, prediction_c_ready, prediction_error;""")
    source = change(source, """    logic chroma_lower_half;
    logic [3:0] luma_input_y;
    logic [2:0] chroma_input_y;
    logic [7:0] y_dc, c_dc;
    logic [63:0] chroma_edge;""", "")
    start = source.index("    function automatic logic [7:0] mean_y")
    end = source.index("    assign idle", start)
    source = source[:start] + source[end:]
    start = source.index("    assign supported_modes")
    end = source.index("    assign is_i16_dc", start)
    source = source[:start] + ("    assign use_left = left_available && header_address % 16'd240 != 0;\n") + source[end:]
    source = change(source, "!reset && idle && c_ready", "!reset && idle && predictions_ready && c_ready")
    source = change(source, "phase == CHROMA && c_in_ready", "phase == CHROMA && prediction_c_ready && c_in_ready")
    source = change(source, "is_i16_dc ? i16_ready", "is_i16_dc ? (prediction_y_ready && i16_ready)")
    start = source.index("    assign chroma_lower_half")
    end = source.index("    assign pixels_valid", start)
    source = source[:start] + """    avc_uhd_prediction_blocks predictions (
        .clk, .reset(reset || slice_start || phase == DISCARD), .start(new_mb), .predict_luma(!header_transform_8x8),
        .ready(predictions_ready), .y_done(prediction_y_ready), .chroma_done(prediction_c_ready), .error(prediction_error),
        .luma_mode(header_i16_mode), .chroma_mode(header_chroma_mode), .above_available(header_top_available),
        .left_available(use_left), .corner_available(header_top_left_available), .above(header_top_pixels),
        .left({left_chroma[1], left_chroma[0], left_y}), .corner(header_top_left_pixels),
        .y_index(i16_input_index), .c_index(c_input_index[2:0]), .y_block(i16_prediction), .c_block(c_prediction)
    );

""" + source[end:]
    source = change(source, "avc_uhd_intra8_left_luma i8", "avc_uhd_intra8_two_edges i8")
    source = change(source, ".external_left_available(left_available),", """.external_left_available(use_left),
        .external_above_available(header_top_available), .external_above_right_available(header_top_right_available),
        .external_above_left_available(header_top_left_available), .external_above(header_top_pixels[127:0]),
        .external_above_right(header_top_right_y), .external_above_left(header_top_left_pixels[7:0]),""")
    source = change(source, "new_mb && header_transform_8x8 && supported_modes", "new_mb && header_transform_8x8")
    source = change(source, "phase == LUMA && is_i16_dc && !block_error",
                    "phase == LUMA && is_i16_dc && prediction_y_ready && !block_error")
    source = change(source, ".start_valid(new_mb && supported_modes)", ".start_valid(new_mb)")
    source = change(source, ".in_valid(block_valid && phase == CHROMA)", ".in_valid(block_valid && phase == CHROMA && prediction_c_ready)")
    source = change(source, "failed <= !supported_modes;", "failed <= 0;")
    for stale in ("saved_left_y <= left_y;", "saved_left_chroma <= left_chroma;",
                  "saved_i16_mode <= header_i16_mode;", "saved_chroma_mode <= header_chroma_mode;"):
        source = change(source, f"                {stale}\n", "")
    source = change(source, "            if (block_valid && block_ready) begin",
                    "            if (!idle && prediction_error) failed <= 1;\n"
                    "            if (block_valid && block_ready) begin")
    return source


def connection(path, count):
    source = path.read_text().replace("MAX_MACROBLOCKS(241)", f"MAX_MACROBLOCKS({count})", 1)
    source = change(source, "    logic pending, retire_ready;",
                    """    logic pending, retire_ready;
    logic neighbor_top_right_available, neighbor_top_left_available;
    logic saved_top_right_available, saved_top_left_available;
    logic [255:0] neighbor_top_right_pixels;
    logic [23:0] neighbor_top_left_pixels, saved_top_left_pixels;
    logic [63:0] saved_top_right_y;""")
    source = change(source, ".top_right_available(), .top_left_available(),",
                    ".top_right_available(neighbor_top_right_available), .top_left_available(neighbor_top_left_available),")
    source = change(source, ".top_right_pixels(), .top_left_pixels(),",
                    ".top_right_pixels(neighbor_top_right_pixels), .top_left_pixels(neighbor_top_left_pixels),")
    source = change(source, "                saved_pixel_top_available <= neighbor_top_available;",
                    """                saved_pixel_top_available <= neighbor_top_available;
                saved_top_right_available <= neighbor_top_right_available;
                saved_top_left_available <= neighbor_top_left_available;
                saved_top_right_y <= neighbor_top_right_pixels[63:0];
                saved_top_left_pixels <= neighbor_top_left_pixels;""")
    source = change(source, "avc_uhd_i_row_cross_reconstruct reconstruction", "avc_uhd_i_live_i8_reconstruct reconstruction")
    source = change(source, ".header_top_available(saved_pixel_top_available), .header_top_pixels(saved_pixel_top),",
                    """.header_top_available(saved_pixel_top_available), .header_top_pixels(saved_pixel_top),
        .header_top_right_available(saved_top_right_available), .header_top_left_available(saved_top_left_available),
        .header_top_right_y(saved_top_right_y), .header_top_left_pixels(saved_top_left_pixels),""")
    return source
