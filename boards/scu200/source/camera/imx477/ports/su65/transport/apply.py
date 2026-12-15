"""Specialize a staged paired-fast SCU200 tree for single-request cam3 DMA."""
import argparse
from pathlib import Path

HERE = Path(__file__).resolve().parent


def splice(text, start, stop, replacement):
    if text.count(start) != 1 or text.count(stop) != 1:
        raise ValueError(f"unexpected source between {start!r} and {stop!r}")
    return text[:text.index(start)] + replacement + text[text.index(stop):]


def apply(root):
    common = root / "rtl/common"
    mover = common / "pcie_queued_codec_transport.sv"
    bridge = common / "codec_clock_bridge.sv"
    bd = root / "vivado/lpddr_interface.tcl"
    shell = (root / "vivado/full_shell.tcl").read_text()
    profile = root / "profile.txt"
    if profile.is_file() and profile.read_text().split()[0] != "paired-fast":
        raise ValueError("cam3 requires the paired-fast profile")
    if "set tag_property CONFIG.axisten_if_enable_client_tag" not in shell:
        raise ValueError("cam3 requires requester client tags")
    # Retain the complete BD interface, including both clock rewrite anchors.
    header, marker, _ = mover.read_text().partition("    localparam int PACKET_BYTES =")
    if not marker or header.count("FREQ_HZ 250000000") != 2:
        raise ValueError("unexpected transport wrapper")
    body = (HERE / "cam3_body.svh").read_text()
    # The camera consumes a request token, not any of the wide ingress bits.
    # Keep the CDC reset handshake and the ordered egress FIFO unchanged.
    cdc = splice(bridge.read_text(), "    logic ingress_valid,", "    // Keep XPM reset", "")
    cdc = cdc.replace("pcie_online && !ingress_skid_valid", "pcie_online && !hevc_wr_busy && !hevc_full")
    cdc = splice(cdc, "    // Stage packet beats", "    codec_stream_async #(.WIDTH(RESULT_WIDTH+2))", """
    // Every checked cam3 request is exactly one token. Its data and end
    // marker are constants here. Only FIFO occupancy must cross clocks.
    // Keep the XPM pointer synchronizers and reset-busy handshake.
    assign codec_hevc_data = '0;
    assign codec_hevc_last = 1'b1;
    codec_stream_async #(.WIDTH(1)) ingress (
        .wr_clk(pcie_clk), .wr_reset(pcie_fifo_reset),
        .wr_enable(pcie_hevc_valid && pcie_hevc_ready), .wr_data(1'b0),
        .full(hevc_full), .wr_busy(hevc_wr_busy),
        .rd_clk(codec_clk), .rd_enable(codec_hevc_valid && codec_hevc_ready),
        .rd_data(), .empty(hevc_empty), .rd_busy(hevc_rd_busy)
    );
""")
    if "ingress_skid" in cdc:
        raise ValueError("unexpected CDC ingress")
    tcl = bd.read_text()
    anchor = "set mover [create_bd_cell -type module -reference pcie_queued_codec_transport user_application]"
    if tcl.count(anchor) != 1:
        raise ValueError("unexpected BD assembly")
    tcl = tcl.replace(anchor, """if {!$paired_camera || !$pair_metadata || $pair_wide || !$wide || $picture_fence} {
    error "The compact cam3 transport requires paired-fast and byte egress"
}
""" + anchor)
    mover.write_text(header + body)
    bridge.write_text(cdc)
    bd.write_text(tcl)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    apply(parser.parse_args().candidate.resolve())
