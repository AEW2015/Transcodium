#!/usr/bin/env python3
"""Stage equivalent C2H admission bounds without serial length adders."""

import argparse
import json
from pathlib import Path

from stage_c2h_ar import PROJECT, checked_deck, digest, replace, write_decks


SOURCE = "prepared/native_dma/hawkeye_dma_c2h.sv"
SOURCE_SHA256 = "6f33029b55f6354a3bfcf8b185428800823adf5721bcf984597e56e657e14597"
BEFORE = """    wire [32:0] transfer_span = marker_offset + 33'd4;
    wire [64:0] host_limit = {1'b0, cmd_host_base} + {32'd0, transfer_span};
    wire range_ok = (DUAL_SLOT || !lease_slot) && lease_length != 0 && lease_length <= MAX_RESULT &&
                    cmd_host_base != 0 && cmd_host_base[4:0] == 0 && !host_limit[64] &&
                    transfer_span <= {1'b0, cmd_host_span};"""
AFTER = """    // Reserve four bytes for the marker, then round the host budget down to
    // the same 32-byte boundary used to round the payload up.
    wire [31:0] before_marker = cmd_host_span - 32'd4;
    wire [31:0] span_budget = {before_marker[31:5], 5'd0};
    // At an aligned host base, the last addressable aligned marker slot is
    // still large enough for the four-byte write.
    wire [63:0] address_budget = {~cmd_host_base[63:5], 5'd0};
    wire range_ok = (DUAL_SLOT || !lease_slot) && lease_length != 0 && lease_length <= MAX_RESULT &&
                    cmd_host_base != 0 && cmd_host_base[4:0] == 0 && cmd_host_span >= 32'd4 &&
                    lease_length <= span_budget && {32'd0, lease_length} <= address_budget;"""


def candidate(source):
    if digest(source) != SOURCE_SHA256:
        raise ValueError("expected the active source-pinned P4 C2H controller")
    return replace(source.decode(), BEFORE, AFTER).encode()


def stage(control, output):
    parent = json.loads((control / "fit-project/preparation.json").read_text())["expected_base_id"]
    fit, fit_sources = checked_deck(control / "fit-project", parent)
    model, model_sources = checked_deck(control / "model-project", parent)
    if any(data != model_sources[name] for name, data in fit_sources.items() if name != f"{PROJECT}.qsf"):
        raise ValueError("model and fit sources differ")
    changed = candidate(fit_sources[SOURCE])
    directed = json.loads(Path(__file__).with_name("c2h-range-comparison.json").read_text())
    if directed["candidate_sha256"] != digest(changed):
        raise ValueError("staged C2H range differs from the directed comparison")
    identity = {**fit["base_id_preimage"], "parent": parent, "p4_c2h_range_sha256": digest(changed),
                "quartus_qsf_sha256": fit["direct_files"][f"{PROJECT}.qsf"]}
    print(write_decks(output, {"fit-project": (fit, fit_sources), "model-project": (model, model_sources)},
                      {SOURCE: changed}, identity))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    stage(args.control, args.output)


if __name__ == "__main__":
    main()
