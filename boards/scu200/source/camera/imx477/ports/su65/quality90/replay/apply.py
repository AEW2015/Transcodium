"""Specialize a staged SCU200 split replay tree for direct i421 delivery."""
import argparse
from pathlib import Path
from shutil import copyfile

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1] / "transport/cam3_body.svh"


def change(text, start, replacement, end=None):
    if end is not None:
        start = text[text.index(start):text.index(end, text.index(start))]
    if text.count(start) != 1:
        raise ValueError(f"Unexpected number of anchors for {start!r}")
    return text.replace(start, replacement)


def apply(root):
    common = root / "rtl/common"
    mover = common / "pcie_queued_codec_transport.sv"
    bd = root / "vivado/lpddr_interface.tcl"
    if (root / "camera").exists() or "CONFIG.INPUT_FOURCC 0x31323469" not in bd.read_text():
        raise ValueError("Expected the i421 replay tree")
    if "CONFIG.axisten_if_enable_client_tag" not in (root / "vivado/full_shell.tcl").read_text():
        raise ValueError("Requester client tags required")
    header, marker, _ = mover.read_text().partition("    localparam int PACKET_BYTES =")
    if not marker or header.count("FREQ_HZ 250000000") != 2:
        raise ValueError("Unexpected standard transport")
    header = change(header, "parameter int READ_WINDOW = 1,", "parameter int READ_WINDOW = 2,")
    # Share the qualified two-entry queue, software/reset epoch controller,
    # posted writer, output limit checks, and readback fence with cam3.
    body = BASE.read_text()
    body = change(body, "    // Specialization", """    localparam int FRAME_BYTES = 3133440;
    localparam logic [7:0] FENCE_TAG = 8'h1f;
    logic rx_pending, rx_offered, rx_fault, rx_active;
""", "    localparam int MAX_BYTES")
    body = change(body, "IDLE, READ_CMD, WAIT_CMD, TOKEN, FILL", "IDLE, FILL")
    body = change(body, "force_stop || codec_error ||", "force_stop || codec_error || rx_fault ||")
    body = change(body, "phase == IDLE && codec_link_ready &&",
                  "phase == IDLE && !rx_pending && !rx_offered && codec_link_ready &&")
    body = change(body, "submit_bytes == 4", "submit_bytes == FRAME_BYTES")
    body = change(body, "assign submit_ready = !stopping && phase == IDLE;",
                  "assign submit_ready = !stopping && phase == IDLE && (!rx_active || prefetched);")
    body = change(body, "    assign hevc_valid", "", "    assign av1_ready")
    body = change(body, "    logic [63:5] address,", (HERE / "requester.svh").read_text(),
                  "    logic bad_rc, matching_tail;")
    body = change(body, "(phase == WAIT_CMD ? CAM3_REQUEST : posted_word)", "posted_word")
    body = change(body, "phase != WAIT_CMD && phase != WAIT_FENCE", "phase != WAIT_FENCE")
    body = change(body, "                    address <= submit_source[63:5];\n", "")
    body = change(body, "destination <= submit_destination", "address <= submit_destination")
    body = change(body, "                    phase <= shape_ok ? READ_CMD", """                    phase <= shape_ok ? FILL : COMPLETE;
                end
""", "                FILL, PAD:")
    tcl = change(bd.read_text(), "set video [get_bd_intf_pins -quiet $mover/M_AXI]", """
if {!$raw_replay || !$wide || $camera_av1 || $picture_fence ||
    [get_property CONFIG.READ_WINDOW $mover] ni {2 4 8}} {
    error "Direct i421 requires a tagged replay image"
}
set video [get_bd_intf_pins -quiet $mover/M_AXI]""")
    # The existing glob adds i421_read_window to the project.
    if "glob $rtl/common/*.sv" not in tcl:
        raise ValueError("Expected the common RTL glob")
    copyfile(HERE / "i421_read_window.sv", common / "i421_read_window.sv")
    mover.write_text(header + body)
    bd.write_text(tcl)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    apply(parser.parse_args().candidate.resolve())
