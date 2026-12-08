"""Restart the row-aligned B decoder at its native picture address."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "b_raster"))
from stage_b_raster import ENTROPY as PRIOR_ENTROPY, MOTION as PRIOR_MOTION, TOP as PRIOR_TOP, change


ENTROPY = "pb_b_dispatch_replay_top"
TOP = "sony_b_dispatch_tb"
STATE = "avc_uhd_b_dispatch_syntax_state"
MOTION = "avc_cabac_b_l1_dispatch_motion"
PORTS = """    input logic [15:0] first_mb_in_slice,
    input logic [7:0] first_slice_row,
    output logic slice_top_available,
"""


def stage_state(source, work):
    text = change(source.read_text(), "avc_uhd_p_raster_syntax_state", STATE)
    marker = "    input  logic clk, reset, new_slice, begin_mb,\n"
    text = change(text, marker, marker + """    input logic [15:0] first_mb_in_slice,
    input logic [7:0] first_slice_row,
""")
    text = change(text, "    logic [7:0] next_column;", "    logic [7:0] next_column, active_first_row;")
    text = change(text, "assign top_available = mb_y != 0;", "assign top_available = mb_y != active_first_row;")
    text = change(text, "{mb_address, mb_x, mb_y} <= '0;",
                  """{mb_address, mb_x, mb_y} <= reset ? '0 : {first_mb_in_slice, 8'd0, first_slice_row};
            active_first_row <= reset ? 8'd0 : first_slice_row;""")
    path = work / f"{STATE}.sv"
    path.write_text(text)
    return path


def stage_motion(source, work):
    text = change(source.read_text(), PRIOR_MOTION, MOTION)
    text = change(text, "    input  logic [7:0] mb_x, mb_y,", "    input logic [7:0] mb_x,\n    input logic slice_top_available,")
    text = change(text, "if (mb_y == 0) return '0;", "if (!slice_top_available) return '0;")
    path = work / f"{MOTION}.sv"
    path.write_text(text)
    return path


def stage_entropy(source, work):
    text = change(source.read_text(), PRIOR_ENTROPY, ENTROPY)
    marker = "    output logic [15:0] macroblock_address,\n"
    text = change(text, marker, marker + PORTS)
    text = change(text, "    assign next_column =", "    assign slice_top_available = top_available;\n    assign next_column =")
    text = change(text, "    avc_uhd_p_raster_syntax_state neighbors (", f"    {STATE} neighbors (")
    marker = "        .initial_qp(slice_qpy[5:0]), .skip_valid(skip_commit), .skip_bin,"
    text = change(text, marker, "        .first_mb_in_slice, .first_slice_row,\n" + marker)
    text = change(text, f"{PRIOR_MOTION} motion_difference", f"{MOTION} motion_difference")
    text = change(text, ".mb_x(macroblock_x), .mb_y(macroblock_y), .infer_direct_motion(inferred_start),",
                  ".mb_x(macroblock_x), .slice_top_available, .infer_direct_motion(inferred_start),")
    text = change(text, "        if (rst) begin\n            type_active <= 0;",
                  "        if (rst || (event_valid && event_ready)) begin\n            type_active <= 0;")
    path = work / f"{ENTROPY}.sv"
    path.write_text(text)
    return path


def stage_top(source, work):
    text = change(source.read_text(), PRIOR_TOP, TOP)
    text = change(text, PRIOR_ENTROPY, ENTROPY)
    marker = "    output logic [15:0] macroblock_address,\n"
    text = change(text, marker, marker + PORTS)
    marker = "    " + ENTROPY + " entropy (\n"
    text = change(text, marker, marker + "        .first_mb_in_slice, .first_slice_row, .slice_top_available,\n")
    path = work / f"{TOP}.sv"
    path.write_text(text)
    return path


def stage_driver(source, work, second_first, second_last, second_terminates):
    text = source.read_text().replace(f"V{PRIOR_TOP}", f"V{TOP}")
    text = change(text, "constexpr unsigned last_macroblock = 3839;", f"""constexpr unsigned second_slice_start = {second_first};
constexpr unsigned last_macroblock = {second_last};
constexpr bool second_slice_terminates = {str(second_terminates).lower()};""")
    text = change(text, "        if (sample.x == 0) {\n            bytes_accepted = 0;",
                  """        const bool new_slice = sample.x == 0 || sample.x == second_slice_start;
        if (new_slice) {
            if (sample.x != 0)
                check(dut.event_ready && bytes_accepted == source_data.size(), "native next slice did not follow a fully drained first VCL");
            bytes_accepted = 0;""")
    text = change(text, """            dut.reset = 1;
            dut.event_valid = dut.slice_finish = dut.mb_valid = dut.update_ready = 0;""",
                  """            // Later slice starts exercise the running instance without a global reset.
            dut.reset = sample.x == 0;
            dut.event_valid = dut.slice_finish = dut.mb_valid = dut.update_ready = 0;""")
    text = change(text, """            dut.slice_qpy = sample.qp;
            dut.event_valid = 1;""",
                  """            dut.slice_qpy = sample.qp;
            dut.first_mb_in_slice = sample.x;
            dut.first_slice_row = sample.x / 240;
            dut.event_valid = 1;""")
    text = change(text, """                  dut.cod_offset == sample.initial && dut.bits_read == 9, "original CABAC initial state differs");""",
                  """                  dut.cod_offset == sample.initial && dut.bits_read == 9 && dut.context_updates == 0,
                  "original CABAC restart was not initialized cleanly");
            check(dut.macroblock_address == sample.x && !dut.slice_top_available,
                  "picture origin or slice-local top availability differs at the new VCL");""")
    marker = "        check(dut.mb_ready && dut.macroblock_address == sample.x, \"next native MB address or ready differs\");"
    text = change(text, marker, marker + """
        const unsigned origin = sample.x >= second_slice_start ? second_slice_start : 0;
        check(dut.slice_top_available == ((sample.x - origin) / 240 != 0), "top neighbor crossed a native slice boundary");""")
    marker = "        uint8_t response_sample = 0;"
    text = change(text, marker, marker + "\n        const bool last_in_window = sample.x + 1 == second_slice_start || sample.x == last_macroblock;")
    text = text.replace("sample.x == last_macroblock && !drained", "last_in_window && !drained")
    text = text.replace("sample.x == last_macroblock && end_seen", "last_in_window && end_seen")
    text = change(text, "const bool original_terminates = sample.x == 3839;",
                  """const bool original_terminates = sample.x + 1 == second_slice_start ||
                    (sample.x == last_macroblock && second_slice_terminates);""")
    text = change(text, "sample.x < last_macroblock || bytes_accepted == source_data.size()",
                  "!last_in_window || bytes_accepted == source_data.size()")
    text = change(text, """    check(argc == 4, "expected native I420 reference, CABAC/motion vectors, and stall count");
    const auto reference = frames(argv[1]);
    std::ifstream input(argv[2]);
    check(bool(input), "could not open private native source vectors");
    const unsigned gap = std::stoul(argv[3]);""",
                  """    check(argc == 5, "expected native I420 reference, two original CABAC vectors, and stall count");
    const auto reference = frames(argv[1]);
    const unsigned gap = std::stoul(argv[4]);""")
    first = text.index("    while (read_case(input, sample)) {")
    last = text.index("    return 0;", first)
    body = text[first:last]
    text = text[:first] + """    for (const auto path : {argv[2], argv[3]}) {
        std::ifstream input(path);
        check(bool(input), "could not open private native source vectors");
""" + "".join(f"    {line}\n" for line in body.splitlines()) + "    }\n" + text[last:]
    path = work / f"{TOP}.cpp"
    path.write_text(text)
    return path
