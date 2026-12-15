"""Add 68-bit CPR3 streaming to a staged single-command paired-fast build."""
import argparse
from pathlib import Path

HERE = Path(__file__).resolve().parent


def replace(text, anchor, new):
    if text.count(anchor) != 1:
        raise ValueError(f"Ambiguous or missing fast DMA anchor {anchor!r}")
    return text.replace(anchor, new)


def splice(text, start, end, replacement):
    return replace(text, text[text.index(start):text.index(end, text.index(start))], replacement)


def apply(root):
    common = root / "rtl/common"
    mover = common / "pcie_queued_codec_transport.sv"
    source = common / "av1_paired_source_output.sv"
    bd = root / "vivado/lpddr_interface.tcl"
    rtl = mover.read_text()
    rtl = replace(rtl, "parameter int RESULT_WIDTH = 8", "parameter int RESULT_WIDTH = 68")
    rtl = replace(rtl, "TOKEN, FILL, PAD,", "TOKEN, FILL,")
    rtl = splice(rtl, "    assign av1_ready =", "    logic [63:5] address,",
                 (HERE / "pack.svh").read_text() + "\n")
    rtl = replace(rtl, "            if (stopping) result_slot <= 0;",
                  """            if (accept_byte && first_byte) result_key <= av1_keyframe;
            if (stopping) result_slot <= 0;""")
    rtl = splice(rtl, "                FILL, PAD:", "                HEAD:",
                 (HERE / "fill.svh").read_text())
    rtl = replace(rtl, "                    if (!rc_good) result_status",
                  "                    posted <= 0;\n                    if (!rc_good) result_status")
    rtl = splice(rtl, "                DISCARD:", "                COMPLETE:", """                DISCARD: if (stopping) phase <= IDLE;
                         else if (bad_line) phase <= FAULT;
                         else if (take_line) begin
                    discard_left <= discard_left - CW'(32);
                    if (line_last) phase <= COMPLETE;
                    else if (discard_left == CW'(32)) phase <= FAULT;
                end
                FAULT: phase <= posted && !force_stop ? FENCE : IDLE;
""")
    tcl = replace(bd.read_text(),
                  'set pair_wide [expr {$pair_metadata && $::env(SCU200_AV1_CAMERA_MODE) eq "paired-wide"}]',
                  'set pair_wide [expr {$pair_metadata && $paired_camera}]')
    tcl = replace(tcl, "|| $pair_wide || !$wide", "|| !$pair_wide || !$wide")
    tcl = replace(tcl, "requires paired-fast and byte egress", "requires paired-fast and 68-bit egress")
    for module in ("codec", "cdc", "mover"):
        if f"set_property CONFIG.RESULT_WIDTH 68 ${module}" not in tcl:
            raise ValueError(f"Missing 68-bit bridge setting for {module}")
    tcl = replace(tcl, "set memory_masters [list $mover]", """foreach endpoint [list $codec $cdc $mover] {
    if {[get_property CONFIG.RESULT_WIDTH $endpoint] != 68} {error "Expected 68-bit CPR3 endpoint $endpoint"}
}
set memory_masters [list $mover]""")
    pair = source.read_text()
    pair = pair[:pair.index("    typedef enum logic")] + (HERE / "paired.svh").read_text()
    pair = replace(pair, "One bounded AXI burst is outstanding at a time.",
                   "Up to four ordered AXI bursts may be outstanding.")
    mover.write_text(rtl)
    source.write_text(pair)
    bd.write_text(tcl)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    apply(parser.parse_args().candidate.resolve())
