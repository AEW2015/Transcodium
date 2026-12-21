"""Stage a row-aligned native VCL restart on the existing P raster decoder."""

from stage_mvd_replay import change

START_PORTS = """    input logic [15:0] first_mb_in_slice,
    input logic [7:0] first_slice_row,
    output logic [7:0] slice_mb_x, slice_mb_y,
    output logic slice_top_available,
"""
START_CONNECTIONS = """        .first_mb_in_slice, .first_slice_row, .slice_mb_x, .slice_mb_y, .slice_top_available,
"""


def stage_syntax_history(path, work):
    source = path.read_text()
    marker = "    input  logic clk, reset, new_slice, begin_mb,\n"
    source = change(source, marker, marker + "    input  logic [15:0] first_mb_in_slice,\n"
                    "    input  logic [7:0] first_slice_row,\n")
    marker = "    logic [7:0] next_column;\n"
    source = change(source, marker, marker + "    logic [7:0] active_first_row;\n")
    source = change(source, "    assign top_available = mb_y != 0;", "    assign top_available = mb_y != active_first_row;")
    source = change(source, "            {mb_address, mb_x, mb_y} <= '0;",
                    "            {mb_address, mb_x, mb_y} <= reset ? '0 : {first_mb_in_slice, 8'd0, first_slice_row};\n"
                    "            active_first_row <= reset ? 8'd0 : first_slice_row;")
    result = work / path.name
    result.write_text(source)
    return result


def stage_local_modes(path, work):
    source = path.read_text()
    source = change(source, "    input  logic [7:0]  mb_x, mb_y,\n",
                    "    input  logic [7:0]  mb_x,\n    input  logic        slice_top_available,\n")
    source = change(source, "mb_y == 0 ? INTER_MODES", "!slice_top_available ? INTER_MODES")
    result = work / path.name
    result.write_text(source)
    return result


def stage_motion_history(path):
    source = path.read_text()
    source = change(source, "    input  logic [7:0] mb_x, mb_y,\n",
                    "    input  logic [7:0] mb_x,\n    input  logic slice_top_available,\n")
    source = change(source, "if (mb_y == 0) return '0;", "if (!slice_top_available) return '0;")
    path.write_text(source)


def stage_pixels(path):
    source = path.read_text()
    source = change(source, "    input  logic [7:0]   mb_x, mb_y,\n",
                    "    input  logic [7:0]   mb_x,\n    input  logic         slice_top_available,\n")
    if source.count("mb_y != 0") != 5:
        raise ValueError("sealed pixel edge availability expressions changed")
    source = source.replace("mb_y != 0", "slice_top_available")
    path.write_text(source)


def stage_entropy(path):
    source = path.read_text()
    marker = "    output logic [15:0] macroblock_address,\n"
    source = change(source, marker, marker + START_PORTS)
    marker = "    logic actual_mb_ready, dispatch_enabled;\n"
    source = change(source, marker, marker + """    logic accept_native_slice;
    assign accept_native_slice = event_valid && event_ready;
    assign slice_top_available = top_available;
    assign {slice_mb_x, slice_mb_y} = {macroblock_x, macroblock_y};
""")
    marker = "    avc_uhd_p_raster_syntax_state neighbors (\n"
    source = change(source, marker, marker + "        .first_mb_in_slice, .first_slice_row,\n")
    source = change(source, "        .mb_x(macroblock_x), .mb_y(macroblock_y),\n"
                            "        .inter_commit", "        .mb_x(macroblock_x), .slice_top_available,\n"
                            "        .inter_commit")
    source = change(source, "        .mb_x(macroblock_x), .mb_y(macroblock_y),\n"
                            "        .in_valid(mvd_start)", "        .mb_x(macroblock_x), .slice_top_available,\n"
                            "        .in_valid(mvd_start)")
    marker = "        end else begin\n            if (skip_valid && skip_ready) begin\n"
    source = change(source, marker, """        end else if (accept_native_slice) begin
            skip_done <= 0;
            skip_error <= 0;
            bits_read <= 0;
            context_updates <= 0;
            saved_context <= 0;
            cached_valid <= 0;
        end else begin
            if (skip_valid && skip_ready) begin
""")
    path.write_text(source)


def stage_top(path):
    source = path.read_text()
    marker = "    output logic [15:0] macroblock_address,\n"
    source = change(source, marker, marker + START_PORTS)
    marker = "    pb_p_raster_replay_top entropy (\n"
    source = change(source, marker, marker + START_CONNECTIONS)
    source = change(source, ".begin_mb(mb_valid && mb_ready), .mb_x(macroblock_x), .mb_y(macroblock_y),",
                    ".begin_mb(mb_valid && mb_ready), .mb_x(macroblock_x), .slice_top_available,")
    path.write_text(source)


def stage_driver(work):
    path = work / "sony_p_raster_tb.cpp"
    source = path.read_text()
    marker = "        if (sample.x == 0) {\n"
    source = change(source, marker, "        const bool new_slice = sample.x == 0 || sample.x == 3840 || sample.x == 7920;\n"
                    "        if (new_slice) {\n")
    source = change(source, "            dut.reset = 1;\n", "            dut.reset = sample.x == 0;\n")
    marker = "            dut.payload = sample.payload;\n"
    source = change(source, marker, marker + """            dut.first_mb_in_slice = sample.x;
            dut.first_slice_row = sample.x / 240;
""")
    marker = "            bytes_accepted = 0;\n"
    source = change(source, marker, marker + "            saw_native_terminate = saw_native_slice_complete = false;\n")
    marker = "        dut.mb_valid = 0;\n        bool skip_seen = false;\n"
    source = change(source, marker, """        dut.mb_valid = 0;
        if (new_slice && sample.x != 0) {
            check(dut.context_updates == 0 && dut.slice_mb_x == 0 && dut.slice_mb_y == sample.x / 240 &&
                  !dut.slice_top_available && !dut.above_available && !dut.above_right_available && !dut.west_available,
                  "native restart retained prior slice state or lost its absolute position");
            std::cout << "NATIVE_RESTART " << sample.x << ' ' << unsigned(dut.slice_mb_x) << ' '
                      << unsigned(dut.slice_mb_y) << ' ' << unsigned(dut.slice_top_available) << ' '
                      << dut.context_updates << ' ' << dut.bits_read << ' ' << dut.cod_range << ' ' << dut.cod_offset
                      << '\\n';
        }
        bool skip_seen = false;
""")
    source = change(source, "    dut.report_native_terminate();\n", "")
    marker = "            std::cout << ' ' << dut.cycles() - start_cycle << '\\n';\n"
    source = change(source, marker, marker + "            if (sample.x == 3839 || sample.x == 7919) dut.report_native_terminate();\n")
    source = change(source, "dut.end_of_slice == (sample.x == 3839)", "dut.end_of_slice == (sample.x == 3839 || sample.x == 7919)")
    source = change(source, "if (sample.x == 3839) saw_native_slice_complete",
                    "if (sample.x == 3839 || sample.x == 7919) saw_native_slice_complete")
    source = change(source, "check(argc == 8,", "check(argc == 11,")
    marker = "    dut.load_intra_weights(intra);\n"
    source = change(source, marker, """    const std::array<IntraCase, 3> later_intra = {read_intra(argv[8]), read_intra(argv[9]), read_intra(argv[10])};
""" + marker)
    marker = "        if (sample.x == final_intra.address + 240) dut.select_intra_edge_check(final_intra);\n"
    source = change(source, marker, marker + """        for (const auto& candidate : later_intra) {
            if (sample.x == candidate.address + 1) {
                dut.load_intra_weights(candidate);
                dut.finish_intra(candidate, gap);
                dut.check_coded_intra_edges(candidate, gap);
            }
            if (sample.x == candidate.address + 240) dut.select_intra_edge_check(candidate);
        }
""")
    source = change(source, "    check(dut.intra_publication_matches() == 224,",
                    "    check(dut.intra_publication_matches() == 416,")
    path.write_text(source)
