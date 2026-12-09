#!/usr/bin/env python3
"""Extract the exact guarded native row completion cone for directed replay."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import re


ROW_SHA = "8d46dba33c9dba35d2545843cb56cfddfb9605071fc6421295dc1368efdb641f"
DEFINITIONS = ("new_slice", "bad_reconstruction", "failed", "abort_lookahead", "latched_lookahead_fault",
               "queue_flush", "done_valid", "done_error", "end_of_slice", "reset_retired_owners")


def extract(original):
    if sha256(original).hexdigest() != ROW_SHA:
        raise ValueError("fault seam needs the exact guarded native row top")
    source = original.decode()
    values = []
    for name in DEFINITIONS:
        matches = re.findall(rf"^\s*((?:wire|assign) {name} = [^;]+;)", source, re.MULTILINE)
        if len(matches) == 2:
            # The old ownership branch ties the experimental fault low.
            matches = [line for line in matches if not line.endswith(" = 0;")]
        if len(matches) != 1:
            raise ValueError(f"missing exact guard definition for {name}")
        values.extend(matches)
    start = source.index("        always_ff @(posedge clk) begin", source.index("if (ENABLE_HEADER_LOOKAHEAD)"))
    end = source.index("\n\n        // The commit", start)
    return """module header_lookahead_fault_seam (
    input logic clk, rst, event_valid, event_ready, pixels_valid, pixels_error,
    input logic syntax_fault, join_fault, bad_termination, bad_syntax_response,
    input logic entropy_done, entropy_error, entropy_end_of_slice, recon_idle, chroma_empty,
    input logic [15:0] first_mb,
    input logic pending, retire_ready,
    output logic abort_lookahead, latched_lookahead_fault, queue_flush, done_valid, done_error,
    output logic end_of_slice, reset_retired_owners,
    output logic [7:0] slice_epoch,
    output logic [15:0] pixel_cursor
);
    logic slice_fault;
""" + "\n".join("    " + line for line in values) + "\n" + source[start:end] + "\nendmodule\n"


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("row_source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.output.open("x") as stream:
        stream.write(extract(args.row_source.read_bytes()))
