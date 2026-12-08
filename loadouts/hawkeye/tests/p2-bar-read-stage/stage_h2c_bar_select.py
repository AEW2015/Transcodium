#!/usr/bin/env python3
"""Carry a dedicated H2C BAR read aperture bit in the existing queued P2 request."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stage_h2c_count import P2_BASE, digest
from stage_leaf import replace


APP = "hawkeye_native_dma_mailbox.sv"
PCIE = "hawkeye_pcie_native_mailbox.sv"
TOP = "hawkeye_prores_av1_fit.sv"
PAYLOAD = "hawkeye_payload_fit.svh"
NATIVE = "prepared/native_dma/"
FABRIC = NATIVE + "hawkeye_payload_transport.sv"
UPLOAD = NATIVE + "hawkeye_dma_h2c_top.sv"
BAR = NATIVE + "hawkeye_dma_h2c_bar.sv"

SOURCE_SHA = {
    APP: "4a55f09343c00db9e90e66625a8d8cf30e85dede78a70fc2aeb3d93131e846fa",
    PCIE: "61e0afb4d8d719bebd41bfc6146fde36994c74bc5a11a1c13f6521afcfd7129f",
    TOP: "79ff3cbd80d846b93da90295594cb55fe6b00793fb78dd963d07bca692fb8313",
    PAYLOAD: "3392ac71baae8242e82f658a095289d010cd03270a5001a14ebb83e99b1ccc98",
    FABRIC: "7c209ba62a5e33791667d9c77286892a954aba512fa7b9438b30bbc71c5403db",
    UPLOAD: "276eaa917027fa88a7c1d8d6a6b35109b73b9c5383c8ba1bd3c6af389ec0ee51",
    BAR: "a7d6cf348838621c14841614565fc56d7b6da789448ca2e7e0f233b16a9a5ec2",
}

AperturePort = ("    input logic [11:0] bar_read_address,",
                "    input logic [11:0] bar_read_address,\n    input logic bar_read_h2c,")
ApertureForward = (".bar_address, .bar_read_address, .bar_write, .bar_writedata, .bar_readdata",
                   ".bar_address, .bar_read_address, .bar_read_h2c, .bar_write, .bar_writedata, .bar_readdata")


def app_candidate(source):
    for old, new in (
        ("    output wire [11:0]   mailbox_read_address,",
         "    output wire [11:0]   mailbox_read_address,\n    output wire          mailbox_read_h2c,"),
        ("    logic [11:0] read_address;", "    logic [11:0] read_address;\n    logic read_h2c, read_mailbox;"),
        ("    assign mailbox_read_address = read_address;",
         "    assign mailbox_read_address = read_address;\n    assign mailbox_read_h2c = read_h2c;"),
        ("function automatic logic [31:0] register_data(input logic [11:0] address);",
         "function automatic logic [31:0] register_data(input logic [11:0] address, input logic mailbox_window);"),
        ("default: return address[11] || (address >= 12'h400 && address < 12'h500) ? mailbox_readdata : 32'd0;",
         "default: return mailbox_window ? mailbox_readdata : 32'd0;"),
        ("            read_address <= 0;",
         "            read_address <= 0;\n            read_h2c <= 0;\n            read_mailbox <= 0;"),
        ("completion_data <= register_data(read_address);",
         "completion_data <= register_data(read_address, read_mailbox);"),
        ("                    read_address <= offset;",
         """                    // Register the read aperture with the already accepted address.
                    // The response stage still samples the selected register on retirement.
                    read_address <= offset;
                    read_h2c <= offset[11:7] == 5'h08;
                    read_mailbox <= offset[11] || bulk_bar;"""),
    ):
        source = replace(source, old, new)
    return source


def bar_candidate(source):
    source = replace(source, *AperturePort)
    source = replace(source, "assign bar_selected = bar_read_address >= ID && bar_read_address < 12'h480;",
                     "assign bar_selected = bar_read_h2c;")
    start = source.index("        case (bar_read_address)\n")
    end = source.index("        endcase\n", start)
    old = source[start:end]
    body = replace(old, "        case (bar_read_address)", "        if (bar_read_h2c) case (bar_read_address[6:0])")
    for register in ("ID", "CAPS", "HOST_LO", "HOST_HI", "SPAN", "LENGTH", "TARGET", "STATUS", "COMPLETED_BYTES", "MAX_LENGTH"):
        body = replace(body, f"            {register}:", f"            {register}[6:0]:")
    return replace(source, old, body)


def candidate(sources: dict[str, bytes]) -> dict[str, bytes]:
    if any(digest(sources[name]) != sha for name, sha in SOURCE_SHA.items()):
        raise ValueError("expected the source-pinned P2 BAR stack")
    revised = {name: data.decode() for name, data in sources.items() if name in SOURCE_SHA}
    revised[APP] = app_candidate(revised[APP])
    revised[PCIE] = replace(revised[PCIE], "    output wire [11:0] bar_read_address,",
                            "    output wire [11:0] bar_read_address,\n    output wire bar_read_h2c,")
    revised[PCIE] = replace(revised[PCIE], ".mailbox_read_address(bar_read_address), .mailbox_write(bar_write),",
                            ".mailbox_read_address(bar_read_address), .mailbox_read_h2c(bar_read_h2c), .mailbox_write(bar_write),")
    revised[TOP] = replace(revised[TOP], "    wire [11:0] bar_address, bar_read_address;",
                           "    wire [11:0] bar_address, bar_read_address;\n    wire bar_read_h2c;")
    revised[TOP] = replace(revised[TOP], "        .bar_read_address(bar_read_address),",
                           "        .bar_read_address(bar_read_address),\n        .bar_read_h2c(bar_read_h2c),")
    revised[PAYLOAD] = replace(revised[PAYLOAD], *ApertureForward)
    revised[FABRIC] = replace(revised[FABRIC], *AperturePort)
    revised[FABRIC] = replace(revised[FABRIC], ApertureForward[0] + "(h2c_bar)", ApertureForward[1] + "(h2c_bar)")
    revised[UPLOAD] = replace(revised[UPLOAD], *AperturePort)
    revised[UPLOAD] = replace(revised[UPLOAD], *ApertureForward)
    revised[BAR] = bar_candidate(revised[BAR])
    return {name: text.encode() for name, text in revised.items()}


def checked_candidate(sources: dict[str, bytes], proof: Path) -> dict[str, bytes]:
    revised = candidate(sources)
    record = json.loads(proof.read_text())
    expected = {"schema": 1, "base_id": P2_BASE, "physical_hardware": False, "clock_by_clock_exact": True,
                "control_source_sha256": SOURCE_SHA, "candidate_source_sha256": {name: digest(data) for name, data in revised.items()},
                "driver_sha256": digest(Path(__file__).with_name("test_h2c_bar_select.py").read_bytes()),
                "testbench_sha256": digest(Path(__file__).with_name("h2c_bar_select_tb.sv").read_bytes()),
                "aperture_reads": 512, "dynamic_reads": 8, "posted_writes": 8}
    if (any(record.get(name) != value for name, value in expected.items()) or
            record.get("cycles_checked", 0) < 520 or record.get("stalled_tx_cycles", 0) < 3):
        raise ValueError("H2C BAR select proof differs from the exact sources or register capture checks")
    return revised


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path, help="pinned P2 source project")
    parser.add_argument("output", type=Path, help="fresh directory for the revised sources")
    args = parser.parse_args()
    changed = candidate({name: (args.control / name).read_bytes() for name in SOURCE_SHA})
    args.output.mkdir()
    for name, data in changed.items():
        path = args.output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
