"""Temporary changes to the sealed native interfaces for the 241-MB integration replay."""

from pathlib import Path


def change(source, old, new, count=1):
    if source.count(old) != count:
        raise ValueError(f"sealed replay source differs at {old}")
    return source.replace(old, new)


def entropy_source(path):
    source = path.read_text().replace("avc_i_first_mb_entropy", "avc_i_row_cross_entropy", 1)
    source = change(source, "    input logic clk, rst,", """    input logic clk, rst,
    input logic neighbor_valid, neighbor_top_available,
    input logic [34:0] neighbor_top_metadata,
    output logic neighbor_ready,""")
    source = change(source, "    logic can_continue;", """    logic can_continue;
    logic saved_top_available;
    logic [34:0] saved_top_metadata;
    logic top_row_last;""")
    source = change(source, "assign type_start = (phase == INIT && start_done && !start_error) || phase == NEXT_TYPE;",
                    "assign type_start = phase == NEXT_TYPE && neighbor_valid;\n"
                    "    assign neighbor_ready = phase == NEXT_TYPE;")
    source = change(source, """assign can_continue = MAX_MACROBLOCKS > 1 && mb_ordinal < MB_COUNT_BITS'(MAX_MACROBLOCKS - 1) &&
                          mb_address % 16'(MB_COLUMNS) != 16'(MB_COLUMNS - 1);""",
                    """assign can_continue = mb_ordinal < MB_COUNT_BITS'(MAX_MACROBLOCKS - 1);
    assign top_row_last = mb_address % 16'(MB_COLUMNS) == 16'(MB_COLUMNS - 1);""")
    source = change(source, ".top_available(1'b0), .top_i16_or_pcm(1'b0), .top_transform_8x8(1'b0),",
                    ".top_available(neighbor_top_available), .top_i16_or_pcm(neighbor_top_metadata[16] || "
                    "neighbor_top_metadata[18]), .top_transform_8x8(neighbor_top_metadata[17]),")
    source = change(source, ".top_available(1'b0)", ".top_available(saved_top_available)", count=4)
    source = change(source, ".top_luma_modes('0)", ".top_luma_modes(saved_top_metadata[15:0])")
    source = change(source, ".top_nonzero_chroma(1'b0)", ".top_nonzero_chroma(saved_top_metadata[19])")
    source = change(source, ".previous_qp_y(left_available ? left_qp : initial_qp), "
                    ".previous_delta_nonzero(left_available && left_delta_nonzero),",
                    ".previous_qp_y(mb_ordinal != 0 ? left_qp : initial_qp), "
                    ".previous_delta_nonzero(mb_ordinal != 0 && left_delta_nonzero),")
    source = change(source, ".top_luma_bottom_edge('0)", ".top_luma_bottom_edge(saved_top_metadata[21:20])")
    source = change(source, ".top_cbp_chroma('0)", ".top_cbp_chroma(saved_top_metadata[23:22])")
    source = change(source, ".top_pcm(1'b0)", ".top_pcm(saved_top_metadata[18])", count=3)
    source = change(source, ".top_i16(1'b0), .top_luma_dc_coded(1'b0)",
                    ".top_i16(saved_top_metadata[16]), .top_luma_dc_coded(saved_top_metadata[24])")
    source = change(source, ".top_luma_ac_coded('0)", ".top_luma_ac_coded(saved_top_metadata[28:25])")
    source = change(source, ".top_chroma_dc_coded('0)", ".top_chroma_dc_coded(saved_top_metadata[30:29])", 2)
    source = change(source, ".top_chroma_ac_coded('0)", ".top_chroma_ac_coded(saved_top_metadata[34:31])", 2)
    source = change(source, "phase <= start_error || !syntax_ready[0] ? DRAIN : TYPE;",
                    "phase <= start_error || !syntax_ready[0] ? DRAIN : NEXT_TYPE;")
    source = change(source, "NEXT_TYPE: phase <= TYPE;", """NEXT_TYPE: if (neighbor_valid) begin
                    saved_top_available <= neighbor_top_available;
                    saved_top_metadata <= neighbor_top_metadata;
                    phase <= TYPE;
                end""")
    source = change(source, "left_available <= 1;", "left_available <= !top_row_last;")
    return source


def pixel_source(path):
    source = path.read_text().replace("avc_uhd_i_pair_reconstruct", "avc_uhd_i_row_cross_reconstruct", 1)
    source = change(source, "    input logic header_valid,", """    input logic header_valid,
    input logic header_top_available,
    input logic [255:0] header_top_pixels,""")
    source = change(source, "    logic [127:0] left_y, saved_left_y;", """    logic [127:0] left_y, saved_left_y, saved_top_y;
    logic use_left, saved_use_left, saved_top_available;
    logic [63:0] above_chroma;
    logic [127:0] saved_top_chroma;
    logic [3:0] luma_input_x;
    logic [2:0] chroma_input_x;""")
    source = change(source, """    assign supported_modes = (header_transform_8x8 || header_i16_mode == 2 ||
                              (header_i16_mode == 1 && left_available)) &&
                             (header_chroma_mode == 0 || (header_chroma_mode == 1 && left_available));""",
                    """    assign use_left = left_available && header_address != 16'd240;
    // The added original cross-row macroblock is Intra16 at column zero.
    assign supported_modes = ((header_transform_8x8 && !header_top_available) || header_i16_mode == 2 ||
                              (header_i16_mode == 1 && use_left) ||
                              (header_i16_mode == 0 && header_top_available)) &&
                             (header_chroma_mode == 0 || (header_chroma_mode == 1 && use_left) ||
                              (header_chroma_mode == 2 && header_top_available));""")
    source = change(source, "assign y_dc = left_available ? mean_y(saved_left_y) : 8'd128;",
                    """assign luma_input_x = {i16_input_index[2], i16_input_index[0], 2'b00};
    assign chroma_input_x = {c_input_index[0], 2'b00};
    assign above_chroma = saved_top_chroma[64*c_input_index[2]+:64];
    assign y_dc = saved_use_left ? mean_y(saved_left_y) :
                  saved_top_available ? mean_y(saved_top_y) : 8'd128;""")
    source = change(source, """assign c_dc = !left_available ? 8'd128 :
                  mean_c(chroma_lower_half ? chroma_edge[63:32] : chroma_edge[31:0]);""",
                    """assign c_dc = saved_use_left ?
                  mean_c(chroma_lower_half ? chroma_edge[63:32] : chroma_edge[31:0]) :
                  saved_top_available ? mean_c(above_chroma[8*chroma_input_x+:32]) : 8'd128;""")
    source = change(source, "{4{saved_i16_mode == 1 ? saved_left_y[8*(int'(luma_input_y)+row)+:8] : y_dc}};",
                    "saved_i16_mode == 0 ? saved_top_y[8*luma_input_x+:32] :\n"
                    "            {4{saved_i16_mode == 1 ? saved_left_y[8*(int'(luma_input_y)+row)+:8] : y_dc}};")
    source = change(source, "{4{saved_chroma_mode == 1 ? chroma_edge[8*(int'(chroma_input_y)+row)+:8] : c_dc}};",
                    "saved_chroma_mode == 2 ? above_chroma[8*chroma_input_x+:32] :\n"
                    "            {4{saved_chroma_mode == 1 ? chroma_edge[8*(int'(chroma_input_y)+row)+:8] : c_dc}};")
    source = change(source, ".external_left_available(left_available)", ".external_left_available(use_left)")
    source = change(source, "                saved_left_y <= left_y;", """                saved_left_y <= left_y;
                saved_use_left <= use_left;
                saved_top_available <= header_top_available;
                saved_top_y <= header_top_pixels[127:0];
                saved_top_chroma <= header_top_pixels[255:128];""")
    return source


def stage(work, sources):
    targets = {"avc_i_first_mb_entropy.sv": ("avc_i_row_cross_entropy.sv", entropy_source),
               "avc_uhd_i_pair_reconstruct.sv": ("avc_uhd_i_row_cross_reconstruct.sv", pixel_source)}
    selected = []
    for source in sources:
        if source.name in targets:
            name, transform = targets[source.name]
            destination = work / name
            destination.write_text(transform(source))
            selected.append(destination)
        else:
            selected.append(source)
    return selected
