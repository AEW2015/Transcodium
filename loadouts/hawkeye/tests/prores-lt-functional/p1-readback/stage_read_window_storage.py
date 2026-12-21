#!/usr/bin/env python3
"""Remove late native return validity from private EMIF word-data enables."""

import json
from pathlib import Path

from stage_transport_timing import digest, replace


HERE = Path(__file__).resolve().parent
BASE = "a43436fe93f7a2495dd28f3c653ceb51fb749eb6b28c62fd24ec472b8e86da93"
READ_WINDOW = "prepared/emif/hawkeye_emif_read_window.sv"
CONTROL_SHA = "71e6a039e9611fb399be32db0b76a36c53d3faf6d21f4f6deced38e0971f0385"
BENCH_SHA = "7598989c86c68c384b945de8c85227cd07af7f0cf7d6a5c9079de73a1312295f"
DIRECTED = HERE / "read-window-storage-directed.json"


def private_storage(original):
    if digest(original) != CONTROL_SHA:
        raise ValueError("expected the exact a43436 ordered read window source")
    source = replace(original.decode(), """            if (native_return) begin
                word_data[fill_index] <= selected[255:0];
                filled[fill_index] <= 1;""", """            if (native_return) begin
                filled[fill_index] <= 1;""")
    anchor = "    always_ff @(posedge clk or negedge reset_n) begin\n"
    return replace(source, anchor, """    // Outstanding return credit points to a reserved, unpublished slot.
    // Sampling while waiting cannot change a visible word. The qualifying
    // native return samples its data and publishes the slot on the same edge.
    always_ff @(posedge clk) begin
        if (return_count != 0)
            word_data[fill_index] <= selected[255:0];
    end

""" + anchor).encode()


def checked_sources(original):
    changed = private_storage(original)
    proof = json.loads(DIRECTED.read_text())
    widths = proof["widths"]
    if (proof["base_id"] != BASE or proof["physical_hardware"] or
            proof["control_sha256"] != CONTROL_SHA or proof["candidate_sha256"] != digest(changed) or
            proof["bench_sha256"] != BENCH_SHA or
            set(widths) != {"256", "512"} or proof["published_latency_delta_cycles"] != 0 or
            any(row["full_depth"] != 16 or row["compared_cycles"] < 180 or row["refills"] < 8 or
                row["output_stalls"] < 50 or row["stray_returns"] != 8 or row["reset_canceled"] < 2
                for row in widths.values())):
        raise ValueError("read-window storage does not match its directed two-width proof")
    return {READ_WINDOW: changed}
