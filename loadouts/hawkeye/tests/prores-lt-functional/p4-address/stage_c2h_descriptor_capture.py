#!/usr/bin/env python3
"""Register the local BAR selector before it enables the wide C2H descriptor."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stage_c2h_ar import digest, replace


P4_BASE = "3fbc067a59c481de0526fb6c29cafb1ac5a75278991b06cc7f070cadfa64a25b"
TOP = "prepared/native_dma/hawkeye_dma_c2h_top.sv"
TOP_SHA = "84edca73ed8b3d8bcadb47b063714abba894f4a5ea1b42d97acd83f5b446be9f"


def sources(project):
    manifest = json.loads((project / "preparation.json").read_text())
    original = (project / TOP).read_bytes()
    if (manifest["expected_base_id"] != P4_BASE or manifest["direct_files"].get(TOP) != TOP_SHA or
            digest(original) != TOP_SHA):
        raise ValueError("the C2H descriptor stage requires the exact P4 C8 successor")
    rtl = replace(original.decode(), "    logic [63:0] cmd_host_base;", """    logic [63:0] cmd_host_base;
    (* preserve, dont_retime *) logic [3:0] descriptor_write;
    logic [31:0] descriptor_data;

    // The held write selectors drive the command-word enables locally.
    // GO and host ACK retain their original acceptance cycles.
    always_ff @(posedge core_clk)
        descriptor_data <= bar_writedata;

    always_ff @(posedge core_clk or negedge reset_n) begin
        if (!reset_n) descriptor_write <= '0;
        else descriptor_write <= state == IDLE && bar_write ?
            {bar_address == MARKER, bar_address == SPAN, bar_address == HOST_HI, bar_address == HOST_LO} : '0;
    end""")
    rtl = replace(rtl, """        end else begin
            case (state)
                IDLE: if (bar_write) begin
                    case (bar_address)
                        HOST_LO: cmd_host_base[31:0] <= bar_writedata;
                        HOST_HI: cmd_host_base[63:32] <= bar_writedata;
                        SPAN: cmd_host_span <= bar_writedata;
                        MARKER: cmd_marker <= bar_writedata;""", """        end else begin
            // An IDLE write can retire alongside GO. The download only
            // samples these words after the lease is admitted.
            if (descriptor_write[0]) cmd_host_base[31:0] <= descriptor_data;
            if (descriptor_write[1]) cmd_host_base[63:32] <= descriptor_data;
            if (descriptor_write[2]) cmd_host_span <= descriptor_data;
            if (descriptor_write[3]) cmd_marker <= descriptor_data;
            case (state)
                IDLE: if (bar_write) begin
                    case (bar_address)""")
    return {TOP: rtl.encode()}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    candidate = sources(args.project)[TOP]
    with args.output.open("xb") as stream:
        stream.write(candidate)
    print(digest(candidate))
